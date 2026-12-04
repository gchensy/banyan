// What the tray shows and what deserves a system notification (docs/13 §4.3): the main process asks
// the sidecar itself, with the launch secret, so the page plays no part and needs no IPC.
//
// Once every two minutes, two small queries: the sidecar's worker wakes up more often than that on its
// own, so this stays inside the idle budget of docs/13 §1.1. Nothing is polled while nothing runs.
import { SECRET_HEADER } from "./window";

export const POLL_INTERVAL_MS = 2 * 60_000;
// The first poll waits for the window's first requests, so the sidecar already knows the window's
// session and the poll shares it instead of starting another (banyan/desktop.py).
const FIRST_POLL_MS = 15_000;
const PAGE = 100;
// Targets that wait for a person: prefilled and waiting to be confirmed, or handed over to be
// published by hand (the same two states as the `publish.ready` event, docs/09 §6).
const WAITING_STATES = ["ready", "awaiting_manual"];

interface JobSummary {
  id: string;
  content_title: string;
  states: Record<string, number>;
}

interface Account {
  id: string;
  display_name: string;
  platform_code: string;
}

interface Page<T> {
  items: T[];
  total: number;
}

export interface WatchEvents {
  pending: (count: number) => void;
  publishReady: (title: string, waiting: number) => void;
  accountExpired: (name: string, platform: string) => void;
}

export class Watcher {
  private timer: NodeJS.Timeout | undefined;
  private waitingByJob: Map<string, number> | undefined; // undefined until the first poll: no notifications for what was already there
  private expired: Set<string> | undefined;
  private running = false;
  private inFlight = false;
  private pendingRefresh = false;

  constructor(
    private readonly origin: string,
    private readonly secret: string,
    private readonly events: WatchEvents,
  ) {}

  start(): void {
    this.running = true;
    this.timer = setTimeout(() => void this.tick(), FIRST_POLL_MS);
  }

  stop(): void {
    this.running = false;
    this.pendingRefresh = false;
    clearTimeout(this.timer);
    this.timer = undefined;
  }

  /** Poll now (the window just closed, a notification was clicked), then on the usual schedule. */
  refresh(): void {
    if (!this.running) return;
    if (this.inFlight) {
      this.pendingRefresh = true;
      return;
    }
    clearTimeout(this.timer);
    this.timer = undefined;
    void this.tick();
  }

  private async tick(): Promise<void> {
    if (!this.running || this.inFlight) return;
    this.inFlight = true;
    clearTimeout(this.timer);
    this.timer = undefined;
    try {
      await this.poll();
    } catch {
      // The sidecar is restarting or busy; the next tick tries again.
    } finally {
      this.inFlight = false;
    }
    if (!this.running) return;
    if (this.pendingRefresh) {
      this.pendingRefresh = false;
      void this.tick();
      return;
    }
    this.timer = setTimeout(() => void this.tick(), POLL_INTERVAL_MS);
  }

  private async get<T>(path: string): Promise<T> {
    const response = await fetch(`${this.origin}/api/v1${path}`, {
      headers: { [SECRET_HEADER]: this.secret, accept: "application/json" },
      signal: AbortSignal.timeout(10_000),
    });
    if (!response.ok) throw new Error(`${path}: ${response.status}`);
    return (await response.json()) as T;
  }

  private async all<T>(path: string): Promise<T[]> {
    const items: T[] = [];
    for (let offset = 0; offset < 10 * PAGE; offset += PAGE) {
      const page = await this.get<Page<T>>(`${path}&limit=${PAGE}&offset=${offset}`);
      items.push(...page.items);
      if (items.length >= page.total || page.items.length < PAGE) break;
    }
    return items;
  }

  async poll(): Promise<void> {
    const jobs = await this.all<JobSummary>("/publish-jobs?status=active");
    if (!this.running) return;
    const waiting = new Map<string, number>();
    for (const job of jobs) {
      const count = WAITING_STATES.reduce((sum, state) => sum + (job.states[state] ?? 0), 0);
      if (count > 0) waiting.set(job.id, count);
    }
    if (this.waitingByJob) {
      for (const job of jobs) {
        const now = waiting.get(job.id) ?? 0;
        if (now > (this.waitingByJob.get(job.id) ?? 0)) this.events.publishReady(job.content_title, now);
      }
    }
    this.waitingByJob = waiting;
    this.events.pending([...waiting.values()].reduce((a, b) => a + b, 0));

    const accounts = await this.all<Account>("/accounts?status=expired");
    if (!this.running) return;
    if (this.expired) {
      for (const account of accounts) {
        if (!this.expired.has(account.id)) this.events.accountExpired(account.display_name, account.platform_code);
      }
    }
    this.expired = new Set(accounts.map((account) => account.id));
  }
}

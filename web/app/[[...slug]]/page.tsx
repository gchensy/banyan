import { App } from "@/components/banyan/app";

/**
 * The only page. `next build` exports it once, for `/`, as out/index.html; the backend answers every
 * other UI path (`/contents/123`) with that same file, and the client route table in
 * components/banyan/routes.tsx picks the screen from the URL (docs/10 §1, §10).
 *
 * This file stays a server component because `generateStaticParams` cannot live in a "use client"
 * module; the app itself is the client component it renders.
 */
export function generateStaticParams() {
  return [{ slug: [] }];
}

export default function Page() {
  return <App />;
}

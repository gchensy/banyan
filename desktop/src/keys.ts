// The two application keys (docs/13 §4.1, docs/11 §3). BANYAN_SECRET_KEY signs CSRF tokens and
// BANYAN_ENCRYPTION_KEY encrypts stored platform tokens: losing the second one loses every stored
// credential, so nothing here ever replaces a key that exists.
//
// With a system keychain (macOS Keychain, Windows DPAPI, Secret Service or KWallet on Linux) the keys
// are sealed with safeStorage into keys.safe in the data folder and handed to the sidecar in its
// environment. Where Linux has no keychain, safeStorage can only fall back to `basic_text`, which is
// obfuscation, not protection; then the shell passes no keys and the sidecar keeps its own
// secrets.env (mode 600) in the data folder, exactly like the Docker image does.
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { safeStorage } from "electron";

const SEALED = "keys.safe";
const PLAIN = "secrets.env";

export type Keys =
  | { store: "keychain"; env: Record<string, string> }
  | { store: "file"; path: string; created: boolean };

export class KeychainError extends Error {}

interface Sealed {
  BANYAN_SECRET_KEY: string;
  BANYAN_ENCRYPTION_KEY: string;
}

async function keychainUsable(): Promise<boolean> {
  if (!(await safeStorage.isAsyncEncryptionAvailable())) return false;
  if (process.platform === "linux") {
    const backend = safeStorage.getSelectedStorageBackend();
    return backend !== "basic_text" && backend !== "unknown";
  }
  return true;
}

/** The same shapes `banyan/keys.py` generates: 64 hex characters, and a padded url-safe base64 Fernet key. */
function newKeys(): Sealed {
  return {
    BANYAN_SECRET_KEY: randomBytes(32).toString("hex"),
    BANYAN_ENCRYPTION_KEY: randomBytes(32).toString("base64").replace(/\+/g, "-").replace(/\//g, "_"),
  };
}

async function seal(file: string, keys: Sealed, mode: "create" | "replace"): Promise<void> {
  const data = await safeStorage.encryptStringAsync(JSON.stringify(keys));
  if (mode === "create") {
    fs.writeFileSync(file, data, { mode: 0o600, flag: "wx" });
    return;
  }
  const temporary = `${file}.tmp`;
  fs.writeFileSync(temporary, data, { mode: 0o600 });
  fs.renameSync(temporary, file);
}

export async function loadKeys(dir: string, log?: (line: string) => void): Promise<Keys> {
  const sealed = path.join(dir, SEALED);
  const plain = path.join(dir, PLAIN);

  if (fs.existsSync(sealed)) {
    // Never fall through to generating keys here: the database holds data encrypted with these.
    if (!(await keychainUsable())) throw new KeychainError("the system keychain is not available");
    let opened: Sealed;
    let shouldReEncrypt = false;
    try {
      const decrypted = await safeStorage.decryptStringAsync(fs.readFileSync(sealed));
      opened = JSON.parse(decrypted.result) as Sealed;
      shouldReEncrypt = decrypted.shouldReEncrypt;
    } catch (error) {
      throw new KeychainError(`could not open ${SEALED}: ${String(error)}`);
    }
    if (!opened.BANYAN_SECRET_KEY || !opened.BANYAN_ENCRYPTION_KEY) {
      throw new KeychainError(`${SEALED} does not hold both keys`);
    }
    if (shouldReEncrypt) {
      try {
        await seal(sealed, opened, "replace");
      } catch (error) {
        log?.(`keys: could not re-encrypt ${SEALED}: ${String(error)}`);
      }
    }
    return { store: "keychain", env: { ...opened } };
  }

  // Keys the sidecar generated earlier, on a system without a keychain: keep using them.
  if (fs.existsSync(plain)) return { store: "file", path: plain, created: false };

  if (await keychainUsable()) {
    const keys = newKeys();
    try {
      await seal(sealed, keys, "create");
    } catch (error) {
      throw new KeychainError(`could not save ${SEALED}: ${String(error)}`);
    }
    return { store: "keychain", env: { ...keys } };
  }
  // The sidecar writes secrets.env itself on its first start (banyan/keys.py).
  return { store: "file", path: plain, created: true };
}

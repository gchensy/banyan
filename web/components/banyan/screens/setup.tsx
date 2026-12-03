"use client";

import { RiShieldUserLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { api, errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import { keys, useMe, useSetupState } from "@/lib/queries";

import { AuthFrame } from "../auth-frame";
import { forgetUserData } from "../auth";
import { navigate } from "../link";
import { Splash } from "../splash";
import { ErrorState } from "../ui/states";
import { FormError } from "../ui/form-error";

/** The backend's rule (services/identity.py), checked here only to say so before submitting. */
const USERNAME = /^[a-z0-9][a-z0-9._-]{2,31}$/;
const MIN_PASSWORD = 10;

/**
 * `/setup`: the first administrator, while the users table is empty. The one-time code is printed in
 * the server log, so only someone who can read the log can claim the instance (docs/13 §3.2).
 */
export function SetupScreen() {
  const { t } = useI18n();
  const client = useQueryClient();
  const me = useMe();
  const setup = useSetupState();
  const [code, setCode] = useState("");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const done = setup.data?.needed === false;
  const signedIn = Boolean(me.data);
  useEffect(() => {
    if (busy) return; // Submitting signs in; the submit handler decides where to go.
    if (signedIn) navigate("/", { replace: true });
    else if (done) navigate("/login", { replace: true });
  }, [busy, signedIn, done]);

  if (setup.isError) {
    return (
      <AuthFrame title={t("setup.title")}>
        <ErrorState error={setup.error} onRetry={() => void setup.refetch()} />
      </AuthFrame>
    );
  }
  if (setup.isPending || me.isPending || ((done || signedIn) && !busy)) return <Splash />;

  const name = username.trim().toLowerCase();
  const usernameBad = name !== "" && !USERNAME.test(name);
  const passwordShort = password !== "" && password.length < MIN_PASSWORD;
  const mismatch = confirm !== "" && confirm !== password;
  const incomplete = !code.trim() || !name || !email.trim() || !password || !confirm;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    if (incomplete || usernameBad || passwordShort || mismatch) return;
    setBusy(true);
    setError(null);
    try {
      await api("/auth/setup", {
        body: {
          code: code.trim().toUpperCase(),
          username: name,
          email: email.trim(),
          display_name: displayName.trim(),
          password,
        },
      });
      forgetUserData(client);
      await Promise.all([
        client.refetchQueries({ queryKey: keys.me }),
        client.refetchQueries({ queryKey: keys.setup }),
      ]);
      navigate("/", { replace: true });
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <AuthFrame title={t("setup.title")} subtitle={t("setup.subtitle")}>
      <form className="flex flex-col gap-4" onSubmit={submit} noValidate>
        <Input
          label={t("setup.code")}
          hint={t("setup.codeHint")}
          value={code}
          onChange={setCode}
          autoComplete="one-time-code"
          autoFocus
          isRequired
          inputDir="ltr"
          fieldClassName="font-mono uppercase"
          placeholder={t("setup.codePlaceholder")}
        />
        <Input
          label={t("fields.username")}
          hint={usernameBad ? t("setup.usernameRule") : undefined}
          isInvalid={usernameBad}
          value={username}
          onChange={setUsername}
          autoComplete="username"
          isRequired
          inputDir="ltr"
        />
        <Input
          label={t("fields.email")}
          type="email"
          value={email}
          onChange={setEmail}
          autoComplete="email"
          isRequired
        />
        <Input
          label={t("fields.display_name")}
          hint={t("setup.displayNameHint")}
          value={displayName}
          onChange={setDisplayName}
          autoComplete="name"
        />
        <Input
          label={t("fields.password")}
          type="password"
          hint={t("setup.passwordRule", { min: MIN_PASSWORD })}
          isInvalid={passwordShort}
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          isRequired
        />
        <Input
          label={t("setup.confirm")}
          type="password"
          hint={mismatch ? t("setup.mismatch") : undefined}
          isInvalid={mismatch}
          value={confirm}
          onChange={setConfirm}
          autoComplete="new-password"
          isRequired
        />
        <FormError message={error ?? (touched && incomplete ? t("setup.incomplete") : null)} />
        <Button type="submit" leadingIcon={RiShieldUserLine} disabled={busy}>
          {busy ? t("setup.creating") : t("setup.create")}
        </Button>
      </form>
    </AuthFrame>
  );
}

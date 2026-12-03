"use client";

import { RiLoginBoxLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { api, errorMessage } from "@/lib/api";
import { useI18n } from "@/lib/i18n/provider";
import { keys, useMe, useSetupState } from "@/lib/queries";

import { AuthFrame } from "../auth-frame";
import { forgetUserData, safeNext } from "../auth";
import { AppLink, navigate } from "../link";
import { Splash } from "../splash";
import { FormError } from "../ui/form-error";

/** `/login`: username or email and a password (docs/09 §2). */
export function LoginScreen() {
  const { t } = useI18n();
  const client = useQueryClient();
  const me = useMe();
  const setup = useSetupState();
  // Read once: the query string only matters for where to go afterwards.
  const [next] = useState(() => safeNext(new URLSearchParams(window.location.search).get("next")));
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const signedIn = Boolean(me.data);
  const setupNeeded = setup.data?.needed === true;
  useEffect(() => {
    if (signedIn) navigate(next, { replace: true });
    else if (setupNeeded) navigate("/setup", { replace: true });
  }, [signedIn, setupNeeded, next]);

  if (me.isPending || signedIn || setupNeeded) return <Splash />;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/auth/login", { body: { login: login.trim(), password } });
      forgetUserData(client);
      await client.refetchQueries({ queryKey: keys.me });
      navigate(next, { replace: true });
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <AuthFrame title={t("auth.loginTitle")} subtitle={t("auth.loginSubtitle")}>
      <form className="flex flex-col gap-4" onSubmit={submit} noValidate>
        <Input
          label={t("auth.login")}
          value={login}
          onChange={setLogin}
          autoComplete="username"
          autoFocus
          isRequired
        />
        <Input
          label={t("auth.password")}
          type="password"
          value={password}
          onChange={setPassword}
          autoComplete="current-password"
          isRequired
        />
        <FormError message={error} />
        <Button type="submit" leadingIcon={RiLoginBoxLine} disabled={busy || !login.trim() || !password}>
          {busy ? t("auth.signingIn") : t("auth.signIn")}
        </Button>
        {/* Only where sign-up would succeed; a closed instance shows no dead-end link. */}
        {setup.data && setup.data.signup_mode !== "closed" && (
          <p className="text-center text-body-2-regular text-text-secondary">
            {t("auth.noAccount")}{" "}
            <AppLink
              href="/signup"
              className="rounded-sm text-status-blue-text outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring"
            >
              {t("auth.signUp")}
            </AppLink>
          </p>
        )}
      </form>
    </AuthFrame>
  );
}

"use client";

import { RiLoginBoxLine, RiTimeLine, RiUserAddLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";

import { Button, ButtonLink } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { api, errorMessage, type Schemas } from "@/lib/api";
import { MIN_PASSWORD, USERNAME } from "@/lib/identity";
import { useI18n } from "@/lib/i18n/provider";
import { keys, useMe, useSetupState } from "@/lib/queries";

import { forgetUserData } from "../auth";
import { AuthFrame } from "../auth-frame";
import { AppLink, appLink, navigate } from "../link";
import { Splash } from "../splash";
import { FormError } from "../ui/form-error";
import { ErrorState } from "../ui/states";

/**
 * `/signup` (docs/09 §2): how it ends depends on `BANYAN_SIGNUP_MODE`. In `approval` mode the new
 * user waits for an administrator; in `open` mode they are signed in straight away; `closed` has no
 * form at all. The mode comes from `GET /auth/setup`, so the screen never offers a dead end.
 */
export function SignupScreen() {
  const { t } = useI18n();
  const client = useQueryClient();
  const me = useMe();
  const setup = useSetupState();
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [waiting, setWaiting] = useState<string | null>(null);

  const signedIn = Boolean(me.data);
  const setupNeeded = setup.data?.needed === true;
  useEffect(() => {
    if (busy) return; // Open sign-up signs in; the submit handler decides where to go.
    if (signedIn) navigate("/", { replace: true });
    else if (setupNeeded) navigate("/setup", { replace: true });
  }, [busy, signedIn, setupNeeded]);

  if (setup.isError) {
    return (
      <AuthFrame title={t("signup.title")}>
        <ErrorState error={setup.error} onRetry={() => void setup.refetch()} />
      </AuthFrame>
    );
  }
  if (setup.isPending || me.isPending || ((signedIn || setupNeeded) && !busy)) return <Splash />;

  const toLogin = (
    <ButtonLink variant="secondary" leadingIcon={RiLoginBoxLine} {...appLink("/login")}>
      {t("signup.toLogin")}
    </ButtonLink>
  );

  if (waiting) {
    return (
      <AuthFrame title={t("signup.waitingTitle")}>
        <div className="flex flex-col items-start gap-4">
          <span className="flex size-12 items-center justify-center rounded-2xl bg-status-yellow-background">
            <RiTimeLine className="size-6 text-status-yellow-text" aria-hidden />
          </span>
          <p className="text-body-regular text-text-secondary">{t("signup.waitingBody", { username: waiting })}</p>
          {toLogin}
        </div>
      </AuthFrame>
    );
  }

  if (setup.data.signup_mode === "closed") {
    return (
      <AuthFrame title={t("signup.closedTitle")} subtitle={t("signup.closedBody")}>
        {toLogin}
      </AuthFrame>
    );
  }

  const name = username.trim().toLowerCase();
  const usernameBad = name !== "" && !USERNAME.test(name);
  const passwordShort = password !== "" && password.length < MIN_PASSWORD;
  const mismatch = confirm !== "" && confirm !== password;
  const incomplete = !name || !email.trim() || !password || !confirm;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    if (incomplete || usernameBad || passwordShort || mismatch) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api<Schemas["SignupOut"]>("/auth/signup", {
        body: { username: name, email: email.trim(), display_name: displayName.trim(), password },
      });
      if (result.requires_approval) {
        setWaiting(result.user.username);
        setBusy(false);
        return;
      }
      // Open sign-up: the account is active, so sign in with what was just typed.
      await api("/auth/login", { body: { login: result.user.username, password } });
      forgetUserData(client);
      await client.refetchQueries({ queryKey: keys.me });
      navigate("/", { replace: true });
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <AuthFrame
      title={t("signup.title")}
      subtitle={setup.data.signup_mode === "approval" ? t("signup.subtitleApproval") : t("signup.subtitleOpen")}
    >
      <form className="flex flex-col gap-4" onSubmit={submit} noValidate>
        <Input
          label={t("fields.username")}
          hint={usernameBad ? t("setup.usernameRule") : undefined}
          isInvalid={usernameBad}
          value={username}
          onChange={setUsername}
          autoComplete="username"
          autoFocus
          isRequired
          inputDir="ltr"
        />
        <Input label={t("fields.email")} type="email" value={email} onChange={setEmail} autoComplete="email" isRequired />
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
        <FormError message={error ?? (touched && incomplete ? t("signup.incomplete") : null)} />
        <Button type="submit" leadingIcon={RiUserAddLine} disabled={busy}>
          {busy ? t("signup.creating") : t("signup.create")}
        </Button>
        <p className="text-center text-body-2-regular text-text-secondary">
          {t("signup.haveAccount")}{" "}
          <AppLink href="/login" className="rounded-sm text-status-blue-text outline-none hover:underline focus-visible:ring-2 focus-visible:ring-border-focus-ring">
            {t("auth.signIn")}
          </AppLink>
        </p>
      </form>
    </AuthFrame>
  );
}

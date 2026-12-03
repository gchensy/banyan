"use client";

import { RiUserAddLine } from "@remixicon/react";
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/base/buttons/button";
import { Input } from "@/components/base/input/input";
import { api, errorMessage } from "@/lib/api";
import { MIN_PASSWORD, USERNAME } from "@/lib/identity";
import { useI18n } from "@/lib/i18n/provider";
import { keys, type Role } from "@/lib/queries";

import { FormError } from "../ui/form-error";
import { Modal } from "../ui/modal";
import { useNotice } from "../ui/notice";
import { SelectField } from "../ui/select-field";

/**
 * An administrator adds someone directly (`POST /users`), the way in when sign-up is closed. The new
 * user is active at once; the administrator passes the password on and the person can change it.
 */
export function UserForm({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const notify = useNotice();
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("member");
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const name = username.trim().toLowerCase();
  const usernameBad = name !== "" && !USERNAME.test(name);
  const passwordShort = password !== "" && password.length < MIN_PASSWORD;
  const incomplete = !name || !email.trim() || !password;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    if (incomplete || usernameBad || passwordShort) return;
    setBusy(true);
    setError(null);
    try {
      await api("/users", {
        body: { username: name, email: email.trim(), display_name: displayName.trim(), password, role },
      });
      await client.invalidateQueries({ queryKey: keys.usersAll });
      notify(t("users.added", { name: displayName.trim() || name }));
      onClose();
    } catch (err) {
      setError(errorMessage(err, t));
      setBusy(false);
    }
  }

  return (
    <Modal isOpen onClose={onClose} title={t("users.form.title")} description={t("users.form.description")}>
      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
        <Input
          label={t("fields.username")}
          hint={usernameBad ? t("setup.usernameRule") : undefined}
          isInvalid={usernameBad}
          value={username}
          onChange={setUsername}
          autoComplete="off"
          isRequired
          autoFocus
          inputDir="ltr"
        />
        <Input label={t("fields.email")} type="email" value={email} onChange={setEmail} autoComplete="off" isRequired />
        <Input
          label={t("fields.display_name")}
          hint={t("setup.displayNameHint")}
          value={displayName}
          onChange={setDisplayName}
          autoComplete="off"
        />
        <Input
          label={t("users.form.password")}
          type="password"
          hint={t("users.form.passwordHint", { min: MIN_PASSWORD })}
          isInvalid={passwordShort}
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          isRequired
        />
        <SelectField
          label={t("users.columns.role")}
          value={role}
          onChange={(value) => setRole(value as Role)}
          options={[
            { id: "member", label: t("auth.roleMember") },
            { id: "admin", label: t("auth.roleAdmin") },
          ]}
        />
        <FormError message={error ?? (touched && incomplete ? t("users.form.incomplete") : null)} />
        <div className="flex justify-end gap-2">
          <Button variant="secondary" type="button" onClick={onClose}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" leadingIcon={RiUserAddLine} disabled={busy}>
            {busy ? t("common.saving") : t("users.form.create")}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

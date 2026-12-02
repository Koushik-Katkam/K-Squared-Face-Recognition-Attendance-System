"use client";

import { useEffect, useState, type FormEvent } from "react";
import {
  changeAccountPassword, findManagedAccount, getAccountSessions, getDepartments, getStoredUser, issueAccountCode,
  logoutApi, revokeAccountSession,
  type AccountCode, type AccountSession, type DepartmentItem, type ManagedAccount,
} from "@/lib/api";
import AuthenticatorSettings from "./AuthenticatorSettings";

const inputClass = "mt-1 block w-full rounded border border-slate-300 px-3 py-2";
const buttonClass = "rounded border border-slate-300 px-3 py-2 text-sm disabled:opacity-50";

export default function AccountPage() {
  const [role, setRole] = useState("");
  const [sessions, setSessions] = useState<AccountSession[]>([]);
  const [account, setAccount] = useState<ManagedAccount | null>(null);
  const [departments, setDepartments] = useState<DepartmentItem[]>([]);
  const [targetRole, setTargetRole] = useState("FACULTY");
  const [code, setCode] = useState<AccountCode | null>(null);
  const [pending, setPending] = useState(true);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [passwordChanged, setPasswordChanged] = useState(false);
  const managed = role === "ADMIN" || role === "SUPER_ADMIN";

  async function run(action: () => Promise<void>) {
    setPending(true);
    setError("");
    try {
      await action();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "The request could not be completed.");
    } finally {
      setPending(false);
    }
  }

  useEffect(() => {
    const user = getStoredUser();
    setRole(user?.role ?? "");
    void run(async () => {
      setSessions(await getAccountSessions());
      if (user?.role === "ADMIN" || user?.role === "SUPER_ADMIN") {
        setDepartments((await getDepartments() ?? []).filter(
          (department) => user.role === "SUPER_ADMIN" || department.id === user.department_id,
        ));
      }
    });
  }, []);

  function generateCode(event: FormEvent<HTMLFormElement>, path: string) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = new FormData(form);
    if (input.get("employee_id") === "") input.delete("employee_id");
    setCode(null);
    void run(async () => {
      setCode(await issueAccountCode(path, input));
      form.reset();
      setTargetRole("FACULTY");
    });
  }

  function findAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const email = String(new FormData(event.currentTarget).get("email"));
    setCode(null);
    setSelected(null);
    void run(async () => {
      const found = await findManagedAccount(email);
      const foundSessions = await getAccountSessions(found.id);
      setAccount(found);
      setSessions(foundSessions);
    });
  }

  function revoke(session: AccountSession, reason?: string) {
    void run(async () => {
      await revokeAccountSession(session.id, account?.id, reason);
      if (session.current) {
        await logoutApi();
        window.location.assign(role === "STUDENT" ? "/student/login" : "/login");
        return;
      }
      setSelected(null);
      setSessions(await getAccountSessions(account?.id));
    });
  }

  function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = new FormData(form);
    const password = String(input.get("new_password") ?? "");
    if (password !== input.get("confirm_password")) {
      setError("The new passwords must match.");
      return;
    }
    void run(async () => {
      await changeAccountPassword(String(input.get("current_password") ?? ""), password);
      form.reset();
      await logoutApi();
      setPasswordChanged(true);
    });
  }

  if (passwordChanged) {
    return (
      <div className="mx-auto max-w-4xl space-y-3">
        <h1 className="text-2xl font-bold">Password updated</h1>
        <a className="underline" href={role === "STUDENT" ? "/student/login" : "/login"}>Sign in with your new password</a>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <h1 className="text-2xl font-bold">Account security</h1>
      {(managed || role === "DEVELOPER") && <AuthenticatorSettings />}
      {error && <p role="alert" className="rounded border border-red-200 bg-red-50 p-3 text-red-800">{error}</p>}
      {role && (
        <details className="rounded border border-slate-200 p-4">
          <summary className="cursor-pointer font-semibold">Change password</summary>
          <form onSubmit={changePassword} className="mt-3 max-w-md space-y-3 text-sm">
            <label className="block">Current password
              <input name="current_password" className={inputClass} type="password" required autoComplete="current-password" />
            </label>
            <label className="block">New password
              <input name="new_password" className={inputClass} type="password" required autoComplete="new-password"
                minLength={15} maxLength={1024} />
            </label>
            <label className="block">Re-enter new password
              <input name="confirm_password" className={inputClass} type="password" required autoComplete="new-password"
                minLength={15} maxLength={1024} />
            </label>
            <p>Use at least 15 characters. Changing your password ends all current sign-ins.</p>
            <button type="submit" className={buttonClass} disabled={pending}>Update password</button>
          </form>
        </details>
      )}
      {managed && (
        <div className="grid gap-4 md:grid-cols-2">
          <section className="space-y-3 rounded-lg border p-4">
            <h2 className="text-lg font-semibold">Invite an account</h2>
            <form className="space-y-3" onSubmit={(event) => generateCode(event, "/invitations")}>
              <label className="block">Institutional email<input name="email" type="email" className={inputClass} required /></label>
              <label className="block">Full name<input name="full_name" className={inputClass} required minLength={2} maxLength={100} /></label>
              <label className="block">Role
                <select name="role" className={inputClass} value={targetRole} onChange={(event) => setTargetRole(event.target.value)}>
                  <option value="FACULTY">Faculty</option>
                  <option value="SUB_ADMIN">Sub Admin</option>
                  <option value="STUDENT">Student</option>
                  {role === "SUPER_ADMIN" && <option value="ADMIN">Department Admin</option>}
                </select>
              </label>
              <label className="block">Department
                <select name="department_id" className={inputClass} required>
                  <option value="">Select a department</option>
                  {departments.map((department) => <option key={department.id} value={department.id}>{department.name}</option>)}
                </select>
              </label>
              {(targetRole === "FACULTY" || targetRole === "SUB_ADMIN") && (
                <label className="block">Employee ID<input name="employee_id" className={inputClass} required maxLength={50} /></label>
              )}
              <label className="block">Your current password<input name="current_password" className={inputClass} type="password" autoComplete="current-password" required /></label>
              <button type="submit" className={buttonClass} disabled={pending || !departments.length}>Issue invitation code</button>
            </form>
          </section>
          <section className="space-y-3 rounded-lg border p-4">
            <h2 className="text-lg font-semibold">Manage an account</h2>
            <form className="space-y-3" onSubmit={findAccount}>
              <label className="block">Institutional email<input name="email" type="email" className={inputClass} required /></label>
              <button type="submit" className={buttonClass} disabled={pending}>Find account</button>
            </form>
            {account && (
              <form className="space-y-3" onSubmit={(event) => generateCode(event, `/users/${encodeURIComponent(account.id)}/recovery-code`)}>
                <p>{account.email} · {account.role}</p>
                <label className="block">Your current password<input name="current_password" className={inputClass} type="password" autoComplete="current-password" required /></label>
                <button type="submit" className={buttonClass} disabled={pending}>Issue recovery code</button>
              </form>
            )}
          </section>
        </div>
      )}
      {code && (
        <section aria-label="One-time account code" className="space-y-3 rounded-lg border p-4">
          <p>Share this code with the account holder through your institutional verification process. It expires {new Date(code.expires_at).toLocaleString()}.</p>
          <label className="block">One-time code<input className={inputClass} readOnly value={code.code} /></label>
          <button type="button" className={buttonClass} onClick={() => setCode(null)}>Hide code</button>
        </section>
      )}
      <section className="space-y-3 rounded-lg border p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">{account ? `Sessions for ${account.email}` : "Your active sessions"}</h2>
          {account && <button type="button" className={buttonClass} disabled={pending} onClick={() => {
            void run(async () => {
              const own = await getAccountSessions();
              setCode(null);
              setAccount(null);
              setSelected(null);
              setSessions(own);
            });
          }}>Show my sessions</button>}
        </div>
        {pending && <p role="status">Loading…</p>}
        {!pending && !sessions.length && <p>No active sessions.</p>}
        <ul className="divide-y">
          {sessions.map((session) => (
            <li className="space-y-2 py-3" key={session.id}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-sm">
                  <p className="font-medium">{session.current ? "Current session" : "Other session"}</p>
                  <p>Signed in {new Date(session.created_at).toLocaleString()}</p>
                  <p>Expires {new Date(session.expires_at).toLocaleString()}</p>
                </div>
                {selected !== session.id && (
                  <button type="button" className={buttonClass} disabled={pending}
                    onClick={() => setSelected(session.id)}>Revoke session</button>
                )}
              </div>
              {selected === session.id && (
                <form className="space-y-2" onSubmit={(event) => {
                  event.preventDefault();
                  revoke(session, String(new FormData(event.currentTarget).get("reason") ?? ""));
                }}>
                  {account && <label className="block">Reason for revocation
                    <input name="reason" className={inputClass} required minLength={5} maxLength={255} />
                  </label>}
                  <button type="submit" className={buttonClass} disabled={pending}>Confirm revocation</button>
                  <button className={buttonClass} type="button" onClick={() => setSelected(null)}>Cancel</button>
                </form>
              )}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

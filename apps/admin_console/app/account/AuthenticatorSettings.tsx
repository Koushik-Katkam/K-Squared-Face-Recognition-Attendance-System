"use client";

import { useEffect, useState, type FormEvent } from "react";
import {
  getAuthenticatorStatus, logoutApi, saveAuthenticatorCodes, startAuthenticatorSetup,
  type AuthenticatorSetup, type AuthenticatorStatus,
} from "@/lib/api";

const inputClass = "mt-1 block w-full rounded border border-slate-300 px-3 py-2";
const buttonClass = "rounded border border-slate-300 px-3 py-2 text-sm disabled:opacity-50";

export default function AuthenticatorSettings() {
  const [status, setStatus] = useState<AuthenticatorStatus | null>(null);
  const [setup, setSetup] = useState<AuthenticatorSetup | null>(null);
  const [codes, setCodes] = useState<string[]>([]);
  const [reauthenticate, setReauthenticate] = useState(false);
  const [pending, setPending] = useState(true);
  const [error, setError] = useState("");

  async function run(action: () => Promise<void>) {
    setPending(true);
    setError("");
    try {
      await action();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "The authenticator request failed.");
    } finally {
      setPending(false);
    }
  }

  useEffect(() => {
    void run(async () => setStatus(await getAuthenticatorStatus()));
  }, []);

  function begin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = new FormData(form);
    form.reset();
    void run(async () => setSetup(await startAuthenticatorSetup(input)));
  }

  function save(event: FormEvent<HTMLFormElement>, confirmation: boolean) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = new FormData(form);
    form.reset();
    void run(async () => {
      const result = await saveAuthenticatorCodes(confirmation ? "confirm" : "recovery-codes", input);
      setSetup(null);
      setCodes(result.recovery_codes);
      setReauthenticate(confirmation);
    });
  }

  return (
    <section className="space-y-3 rounded border border-slate-200 p-4">
      <h2 className="font-semibold">Authenticator</h2>
      {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
      {!status && pending && <p role="status" className="text-sm">Loading authenticator settings…</p>}
      {status && !status.available && <p className="text-sm">Contact your institution to configure authenticator access.</p>}
      {status?.required && codes.length === 0 && <p className="text-sm">Your institution requires an authenticator for privileged sign-ins.</p>}
      {status?.available && codes.length === 0 && (
        status.enrolled ? (
          <details>
            <summary className="cursor-pointer text-sm">Replace recovery codes</summary>
            <form onSubmit={(event) => save(event, false)} className="mt-3 max-w-md space-y-3 text-sm">
              <p>Replacing your codes invalidates every unused recovery code.</p>
              <label className="block">Current password
                <input name="current_password" className={inputClass} type="password" autoComplete="current-password" required />
              </label>
              <VerificationCode />
              <button type="submit" className={buttonClass} disabled={pending}>Replace recovery codes</button>
            </form>
          </details>
        ) : setup ? (
          <div className="space-y-3 text-sm">
            <p>Add a time-based account in your authenticator app with this setup key. Use 6 digits and a 30-second interval.</p>
            <code className="block select-all break-all rounded bg-slate-100 p-2" aria-label="Authenticator setup key">{setup.setup_key}</code>
            <p>Setup expires at {new Date(setup.expires_at).toLocaleTimeString()}.</p>
            <form onSubmit={(event) => save(event, true)} className="max-w-md space-y-3">
              <VerificationCode />
              <button type="submit" className={buttonClass} disabled={pending}>Confirm authenticator</button>
            </form>
            <button type="button" className="underline" disabled={pending} onClick={() => setSetup(null)}>Start a new setup</button>
          </div>
        ) : (
          <form onSubmit={begin} className="max-w-md space-y-3 text-sm">
            <p>Set up an authenticator for this account.</p>
            <label className="block">Current password
              <input name="current_password" className={inputClass} type="password" autoComplete="current-password" required />
            </label>
            <button type="submit" className={buttonClass} disabled={pending}>Generate setup key</button>
          </form>
        )
      )}
      {codes.length > 0 && (
        <div className="space-y-3 text-sm">
          <h3 className="font-semibold">Recovery codes</h3>
          <p>Save these codes somewhere private. Each code works once. This is the only time the codes are shown.</p>
          <ul className="grid select-all gap-1 rounded bg-slate-100 p-3 font-mono text-xs sm:grid-cols-2">
            {codes.map((code) => <li className="break-all" key={code}>{code}</li>)}
          </ul>
          {reauthenticate ? (
            <button type="button" className={buttonClass} disabled={pending} onClick={() => void run(async () => {
              await logoutApi();
              window.location.assign("/login");
            })}>Return to sign-in</button>
          ) : (
            <button type="button" className={buttonClass} onClick={() => setCodes([])}>Hide recovery codes</button>
          )}
        </div>
      )}
    </section>
  );
}

function VerificationCode() {
  return (
    <label className="block">Six-digit authenticator code
      <input className={inputClass} name="code" required inputMode="numeric" autoComplete="one-time-code"
        minLength={6} maxLength={6} pattern="[0-9]{6}" />
    </label>
  );
}

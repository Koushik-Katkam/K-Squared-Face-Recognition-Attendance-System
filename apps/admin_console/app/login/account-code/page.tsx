"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { redeemAccountCode } from "@/lib/api";

export default function AccountCodePage() {
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [pending, setPending] = useState(false);

  async function redeem(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    setPending(true);
    setError("");
    try {
      await redeemAccountCode(new FormData(form));
      form.reset();
      setDone(true);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not redeem the code.");
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="mx-auto max-w-md space-y-5 px-6 py-14">
      <h1 className="text-2xl font-bold">Set your account password</h1>
      {done ? <p role="status">Password set. You can sign in with your institutional email.</p> : (
        <form className="space-y-4" onSubmit={redeem}>
          <p>Use the one-time code issued by your institution to activate your account or recover access.</p>
          <label className="block">One-time code
            <input className="mt-1 w-full rounded border p-2" required name="code" type="password" autoComplete="one-time-code" />
          </label>
          <label className="block">New password
            <input className="mt-1 w-full rounded border p-2" required name="new_password" type="password"
              minLength={15} maxLength={1024} autoComplete="new-password" />
          </label>
          <p className="text-sm text-slate-600">Use at least 15 characters.</p>
          {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
          <button type="submit" className="rounded bg-institutional-navy px-4 py-2 text-white" disabled={pending}>
            {pending ? "Saving…" : "Set password"}
          </button>
        </form>
      )}
      <div className="flex gap-4 text-sm underline">
        <Link href="/login">Staff sign-in</Link>
        <Link href="/student/login">Student sign-in</Link>
      </div>
    </main>
  );
}

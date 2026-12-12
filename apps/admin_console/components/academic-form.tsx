"use client";

/**
 * Shared building blocks for the academic-structure / course-offering action
 * panels. Both dialogs follow the same pattern (trigger buttons, overlay
 * modal, labelled fields, cancel/submit footer, reload-on-success submit);
 * it lives here exactly once instead of being copy-pasted per panel.
 */
import React, { useState } from "react";
import { X } from "lucide-react";

export function useFormSubmit(onClose: () => void) {
  const [submitting, setSubmitting] = useState(false);

  const submit = async (
    e: React.FormEvent,
    task: () => Promise<string>,
    errorPrefix: string,
  ) => {
    e.preventDefault();
    setSubmitting(true);
    try {
      const successMessage = await task();
      alert(successMessage);
      onClose();
      window.location.reload();
    } catch (err: any) {
      alert(errorPrefix + err.message);
    } finally {
      setSubmitting(false);
    }
  };

  return { submitting, submit };
}

export function TriggerButton({
  variant,
  icon,
  onClick,
  children,
}: {
  variant: "secondary" | "primary";
  icon: React.ReactNode;
  onClick: () => void;
  children: React.ReactNode;
}) {
  const className =
    variant === "secondary"
      ? "inline-flex items-center space-x-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 hover:bg-slate-50 shadow-xs"
      : "inline-flex items-center space-x-1.5 px-3 py-2 rounded-lg text-xs font-semibold bg-institutional-navy text-white hover:bg-institutional-navy/90 shadow-xs";
  return (
    <button type="button" onClick={onClick} className={className}>
      {icon}
      <span>{children}</span>
    </button>
  );
}

export function TextField({
  id,
  label,
  value,
  onChange,
  placeholder,
  mono = false,
  type = "text",
  required = true,
}: {
  id: string;
  label: string;
  value: string | number;
  onChange: (value: string) => void;
  placeholder?: string;
  mono?: boolean;
  type?: string;
  required?: boolean;
}) {
  return (
    <div>
      <label htmlFor={id} className="block text-xs font-semibold uppercase text-slate-700 mb-1">
        {label}
      </label>
      <input
        id={id}
        type={type}
        required={required}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={`w-full px-3 py-2 text-xs border border-slate-300 rounded-lg focus:ring-2 focus:ring-institutional-navy ${mono ? "font-mono" : ""}`}
      />
    </div>
  );
}

export function SelectField({
  id,
  label,
  value,
  onChange,
  children,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  children: React.ReactNode;
}) {
  return (
    <div>
      <label htmlFor={id} className="block text-xs font-semibold uppercase text-slate-700 mb-1">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="w-full px-3 py-2 text-xs border border-slate-300 rounded-lg focus:ring-2 focus:ring-institutional-navy"
      >
        {children}
      </select>
    </div>
  );
}

export function FormActions({
  onCancel,
  submitting,
  submitLabel,
}: {
  onCancel: () => void;
  submitting: boolean;
  submitLabel: string;
}) {
  return (
    <div className="flex justify-end space-x-2 pt-2">
      <button
        type="button"
        onClick={onCancel}
        className="px-3 py-1.5 text-xs font-semibold rounded-lg text-slate-600 hover:bg-slate-100"
      >
        Cancel
      </button>
      <button
        type="submit"
        disabled={submitting}
        className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-institutional-navy text-white hover:bg-institutional-navy/90 disabled:opacity-50"
      >
        {submitting ? "Saving..." : submitLabel}
      </button>
    </div>
  );
}

export function ActionModal({
  title,
  icon,
  onClose,
  onSubmit,
  tight = false,
  children,
}: {
  title: string;
  icon: React.ReactNode;
  onClose: () => void;
  onSubmit: (e: React.FormEvent) => void;
  tight?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className="fixed inset-0 bg-slate-900/60 backdrop-blur-xs flex items-center justify-center p-4 z-50">
      <div className="bg-white rounded-2xl max-w-sm w-full shadow-xl border border-slate-200 overflow-hidden">
        <div className="px-5 py-3.5 border-b border-slate-200 bg-slate-50/50 flex items-center justify-between">
          <h3 className="font-semibold text-sm text-institutional-navy flex items-center space-x-2">
            {icon}
            <span>{title}</span>
          </h3>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-700">
            <X className="w-4 h-4" />
          </button>
        </div>
        <form onSubmit={onSubmit} className={`p-5 ${tight ? "space-y-3.5" : "space-y-4"}`}>
          {children}
        </form>
      </div>
    </div>
  );
}

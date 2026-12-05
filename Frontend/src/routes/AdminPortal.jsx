import React, { useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, ClipboardPlus, Info, ShieldCheck, Stethoscope } from "lucide-react";
import { ENDPOINTS, post } from "../api";
import { useProfile } from "../auth/ProfileContext";
import ProfileAvatar from "../components/brand/ProfileAvatar";
import { Button } from "../components/ui/Button";
import { Field } from "../components/ui/Field";
import { Input } from "../components/ui/Input";
import { Panel } from "../components/ui/Panel";

export function AdminDashboard() {
  const { user, profile } = useProfile();
  const name = profile?.full_name || user?.full_name || "Administrator";
  return (
    <div className="flex flex-col gap-6">
      <section className="flex flex-col gap-5 rounded-3xl bg-[#0E7C7B] p-6 text-white sm:flex-row sm:items-center sm:justify-between sm:p-8">
        <div><p className="mb-2 mt-0 text-xs font-bold uppercase tracking-[0.15em] text-white/70">Clinic administration</p><h1 className="m-0 font-display text-3xl font-bold tracking-tight">Welcome, {name}</h1><p className="mb-0 mt-2 text-sm text-white/75">Manage doctor access and open the clinic operations workspace.</p></div>
        <ProfileAvatar profile={profile || user} size="lg" className="border-white/30" />
      </section>

      <div className="grid gap-5 md:grid-cols-2">
        <Link to="/admin/doctors" className="group rounded-3xl border border-border bg-white p-6 text-inherit no-underline shadow-[var(--shadow-sm)] transition hover:-translate-y-0.5 hover:shadow-[var(--shadow-md)]">
          <span className="mb-5 inline-flex h-11 w-11 items-center justify-center rounded-xl bg-[#EAF5F2] text-[#0E7C7B]"><Stethoscope size={20} /></span>
          <h2 className="m-0 font-display text-lg font-bold text-ink">Doctor accounts</h2>
          <p className="mb-5 mt-2 text-sm leading-6 text-muted">Create a doctor account through the existing administrator-authorized workflow.</p>
          <span className="inline-flex items-center gap-2 text-sm font-bold text-[#0E7C7B]">Create doctor <ArrowRight size={16} className="transition-transform group-hover:translate-x-1" /></span>
        </Link>
        <Link to="/staff/handoffs" className="group rounded-3xl border border-border bg-white p-6 text-inherit no-underline shadow-[var(--shadow-sm)] transition hover:-translate-y-0.5 hover:shadow-[var(--shadow-md)]">
          <span className="mb-5 inline-flex h-11 w-11 items-center justify-center rounded-xl bg-[#EAF5F2] text-[#0E7C7B]"><ShieldCheck size={20} /></span>
          <h2 className="m-0 font-display text-lg font-bold text-ink">Clinic operations</h2>
          <p className="mb-5 mt-2 text-sm leading-6 text-muted">Open the existing staff console for handoffs, call history, and analytics.</p>
          <span className="inline-flex items-center gap-2 text-sm font-bold text-[#0E7C7B]">Open operations <ArrowRight size={16} className="transition-transform group-hover:translate-x-1" /></span>
        </Link>
      </div>
      <p className="m-0 text-xs leading-5 text-muted">Doctor listing and editing are not available in the current backend API; this workspace does not display fabricated doctor records.</p>
    </div>
  );
}

export function AdminDoctors() {
  const [form, setForm] = useState({ name: "", email: "", phone: "", password: "", specialization: "" });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState(null);
  const change = (key) => (event) => { setForm((current) => ({ ...current, [key]: event.target.value })); setError(""); setCreated(null); };

  const submit = async (event) => {
    event.preventDefault();
    setError("");
    setCreated(null);
    setLoading(true);
    try {
      const result = await post(ENDPOINTS.adminDoctors, {
        name: form.name.trim(),
        email: form.email.trim(),
        phone: form.phone.trim(),
        password: form.password,
        specialization: form.specialization.trim(),
      });
      setCreated(result);
      setForm({ name: "", email: "", phone: "", password: "", specialization: "" });
    } catch (err) {
      setError(err.message || "Doctor account could not be created.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="mx-auto max-w-4xl">
      <div className="mb-6"><p className="mb-2 mt-0 text-xs font-bold uppercase tracking-[0.15em] text-primary">Administrator workflow</p><h1 className="m-0 font-display text-2xl font-bold tracking-tight text-ink">Create a doctor account</h1><p className="mb-0 mt-2 text-sm text-muted">Only an authenticated administrator can create doctor access.</p></div>
      <Panel>
        <div className="mb-6 flex items-start gap-3 rounded-2xl border border-[#D7E9E5] bg-[#F1F8F6] p-4 text-sm leading-6 text-[#47615C]"><Info size={18} className="mt-0.5 shrink-0 text-primary" /><p className="m-0">Use a temporary password and share it through your clinic’s secure process. Dentora does not generate or display default credentials.</p></div>
        {error && <div role="alert" className="mb-5 rounded-xl border border-danger/25 bg-danger-soft px-4 py-3 text-sm text-danger">{error}</div>}
        {created && <div role="status" className="mb-5 rounded-xl border border-[#D7E9E5] bg-[#F1F8F6] px-4 py-3 text-sm text-[#176D68]">Doctor account created successfully. Doctor ID: <strong>{created.doctor_id}</strong>. The doctor can sign in using the email and password you provided.</div>}
        <form onSubmit={submit} className="grid gap-5 sm:grid-cols-2">
          <Field label="Doctor name" htmlFor="doctor-name" required><Input id="doctor-name" autoComplete="name" value={form.name} onChange={change("name")} required maxLength={200} /></Field>
          <Field label="Email address" htmlFor="doctor-email" required><Input id="doctor-email" type="email" autoComplete="email" value={form.email} onChange={change("email")} required maxLength={255} /></Field>
          <Field label="Phone number" htmlFor="doctor-phone" required><Input id="doctor-phone" type="tel" autoComplete="tel" value={form.phone} onChange={change("phone")} required maxLength={40} /></Field>
          <Field label="Specialization" htmlFor="doctor-specialization" required><Input id="doctor-specialization" value={form.specialization} onChange={change("specialization")} required maxLength={200} placeholder="General Dentistry" /></Field>
          <Field label="Initial password" htmlFor="doctor-password" required><Input id="doctor-password" type="password" autoComplete="new-password" value={form.password} onChange={change("password")} required /></Field>
          <div className="flex items-end"><Button type="submit" loading={loading} className="w-full sm:w-auto"><ClipboardPlus size={17} />Create doctor account</Button></div>
        </form>
      </Panel>
    </div>
  );
}

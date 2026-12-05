import React, { useEffect, useRef, useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { ArrowLeft, CalendarCheck, Eye, EyeOff, Lock, ShieldCheck } from "lucide-react";
import { dashboardForRole, isAuthenticated, login, logout } from "../auth";
import { useProfile } from "../auth/ProfileContext";
import { DentoraLogo } from "../components/brand/DentoraLogo";
import { Button } from "../components/ui/Button";
import { Field } from "../components/ui/Field";
import { Input } from "../components/ui/Input";
import { useToast } from "../components/ui/Toast";
import { gsap, prefersReducedMotion } from "../lib/motion";

export default function Login() {
  const [form, setForm] = useState({ email: "", password: "" });
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState("");
  const { add } = useToast();
  const navigate = useNavigate();
  const { user, authLoading, authError, refreshAuth } = useProfile();
  const cardRef = useRef(null);

  useEffect(() => {
    if (prefersReducedMotion() || !cardRef.current) return;
    const ctx = gsap.context(() => {
      gsap.from(cardRef.current, {
        y: 16,
        opacity: 0,
        duration: 0.45,
        ease: "power2.out",
        clearProps: "transform,opacity",
      });
    }, cardRef);
    return () => ctx.revert();
  }, []);

  if (isAuthenticated() && user) return <Navigate to={dashboardForRole(user.role)} replace />;
  if (isAuthenticated() && authError) {
    return <div className="flex min-h-screen flex-col items-center justify-center gap-3 px-5 text-center"><p role="alert" className="m-0 text-sm text-danger">Your saved session couldn’t be verified. Check your connection or sign out to continue.</p><button type="button" onClick={() => refreshAuth().catch(() => null)} className="font-semibold text-primary underline">Try again</button><button type="button" onClick={() => { logout(); window.location.reload(); }} className="text-sm font-semibold text-muted underline">Sign out</button></div>;
  }
  if (isAuthenticated() || authLoading) return <div className="flex min-h-screen items-center justify-center text-sm text-muted" role="status">Checking your Dentora account…</div>;

  const handleSubmit = async (e) => {
    e.preventDefault();
    setFormError("");
    const nextErrors = {};
    if (!form.email.trim()) nextErrors.email = "Email address is required";
    if (!form.password) nextErrors.password = "Password is required";
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) return;

    setLoading(true);
    try {
      const res = await login({ email: form.email.trim(), password: form.password });
      const role = res?.user?.role;
      if (!["PATIENT", "DOCTOR", "ADMIN"].includes(role)) {
        logout();
        throw new Error("Your account role could not be verified. Please contact the clinic administrator.");
      }
      add({
        title: "Welcome back",
        message: "You are signed in to Dentora.",
        variant: "success",
        duration: 4000,
      });
      navigate(dashboardForRole(role), { replace: true });
    } catch (err) {
      const msg = err.message || "Invalid email or password.";
      setFormError(msg);
      add({
        title: "Sign in failed",
        message: msg,
        variant: "danger",
        duration: 5000,
      });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-canvas lg:grid lg:grid-cols-12">
      {/* Left Brand Showcase */}
      <aside className="hidden flex-col justify-between bg-primary p-10 text-white lg:col-span-5 lg:flex xl:p-14">
        <div>
          <Link to="/" className="inline-flex items-center gap-2 text-xs font-semibold text-white/80 transition-colors hover:text-white">
            <ArrowLeft size={14} />
            Back to Dentora home
          </Link>
          <div className="mt-10">
            <DentoraLogo size="large" variant="light" tagline />
          </div>
        </div>

        <div className="max-w-md space-y-6">
          <h1 className="m-0 font-display text-3xl font-bold leading-tight tracking-[-0.02em]">
            Verified front-desk scheduling for patients and dental teams.
          </h1>
          <p className="m-0 text-sm leading-relaxed text-white/80">
            Sign in with your patient, doctor, or clinic administrator account to manage appointments or open the clinic console.
          </p>
          <div className="grid grid-cols-1 gap-3 pt-2 text-xs">
            <div className="flex items-center gap-3 rounded-2xl bg-white/10 px-4 py-3">
              <CalendarCheck size={17} className="shrink-0" />
              <span>Real-time slot checking against PostgreSQL dentist schedules</span>
            </div>
            <div className="flex items-center gap-3 rounded-2xl bg-white/10 px-4 py-3">
              <ShieldCheck size={17} className="shrink-0" />
              <span>Role-isolated access for Patients, Doctors, and Administrators</span>
            </div>
          </div>
        </div>

        <p className="m-0 text-xs text-white/65">
          Receptionist only · No medical diagnosis or prescription
        </p>
      </aside>

      {/* Right Form Panel */}
      <main className="flex min-h-screen flex-col items-center justify-center px-4 py-10 sm:px-6 lg:col-span-7">
        <div ref={cardRef} className="w-full max-w-[440px]">
          <div className="mb-6 flex items-center justify-between lg:hidden">
            <Link to="/" className="inline-flex items-center gap-1.5 text-xs font-semibold text-muted hover:text-ink">
              <ArrowLeft size={14} />
              Home
            </Link>
            <DentoraLogo size="small" />
          </div>

          <div className="rounded-[24px] border border-border bg-surface p-6 shadow-[var(--shadow-md)] sm:p-8">
            <div className="mb-6">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-primary-soft px-2.5 py-1 text-[0.6875rem] font-semibold text-primary">
                <Lock size={12} />
                Secure Sign In
              </span>
              <h2 className="mt-3 mb-0 font-display text-2xl font-bold tracking-[-0.02em] text-ink">
                Sign in to Dentora
              </h2>
              <p className="mt-1.5 mb-0 text-sm text-muted">
                Access your patient booking desk or clinic staff console.
              </p>
            </div>

            {formError && (
              <div
                role="alert"
                className="mb-5 rounded-xl border border-danger/25 bg-danger-soft px-3.5 py-2.5 text-xs font-medium text-danger"
              >
                {formError}
              </div>
            )}

            <form onSubmit={handleSubmit} className="flex flex-col gap-4" noValidate>
              <Field label="Email address" htmlFor="login-email" required error={errors.email}>
                <Input
                  id="login-email"
                  type="email"
                  placeholder="you@example.com"
                  value={form.email}
                  onChange={(e) => {
                    setForm({ ...form, email: e.target.value });
                    if (errors.email) setErrors((prev) => ({ ...prev, email: "" }));
                  }}
                  autoComplete="email"
                />
              </Field>

              <Field label="Password" htmlFor="login-password" required error={errors.password}>
                <div className="relative">
                  <Input
                    id="login-password"
                    type={showPassword ? "text" : "password"}
                    placeholder="Enter your password"
                    value={form.password}
                    onChange={(e) => {
                      setForm({ ...form, password: e.target.value });
                      if (errors.password) setErrors((prev) => ({ ...prev, password: "" }));
                    }}
                    error={errors.password}
                    autoComplete="current-password"
                    className="pr-11"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((v) => !v)}
                    className="absolute right-2 top-1/2 inline-flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface-soft hover:text-ink"
                    aria-label={showPassword ? "Hide password" : "Show password"}
                  >
                    {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                </div>
              </Field>

              <Button type="submit" loading={loading} className="mt-1 w-full">
                Sign in
              </Button>
            </form>

            <div className="mt-6 border-t border-border pt-5 text-center text-sm text-muted">
              New patient at our clinic?{" "}
              <Link to="/register" className="font-semibold text-primary hover:underline">
                Create an account
              </Link>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}

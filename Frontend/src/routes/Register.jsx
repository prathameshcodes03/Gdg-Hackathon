import React, { useEffect, useRef, useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { ArrowLeft, CheckCircle2, Eye, EyeOff, UserPlus } from "lucide-react";
import { isAuthenticated, login, registerPatient } from "../auth";
import { DentoraLogo } from "../components/brand/DentoraLogo";
import { Button } from "../components/ui/Button";
import { Field } from "../components/ui/Field";
import { Input } from "../components/ui/Input";
import { useToast } from "../components/ui/Toast";
import { gsap, prefersReducedMotion } from "../lib/motion";

export default function Register() {
  const [form, setForm] = useState({ name: "", email: "", phone: "", password: "", dateOfBirth: "" });
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState("");
  const { add } = useToast();
  const navigate = useNavigate();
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

  if (isAuthenticated()) {
    return <Navigate to="/call" replace />;
  }

  const validate = () => {
    const nextErrors = {};
    if (!form.name.trim()) nextErrors.name = "Full name is required";
    if (!form.email.trim()) nextErrors.email = "Email address is required";
    else if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email.trim())) {
      nextErrors.email = "Enter a valid email address";
    }
    const digits = form.phone.replace(/\D/g, "");
    if (!form.phone.trim()) nextErrors.phone = "Phone number is required";
    else if (digits.length < 6 || digits.length > 15) {
      nextErrors.phone = "Phone number must contain 6–15 digits";
    }
    if (!form.password) nextErrors.password = "Password is required";
    else if (
      form.password.length < 8 ||
      !/[a-zA-Z]/.test(form.password) ||
      !/\d/.test(form.password)
    ) {
      nextErrors.password = "At least 8 characters with 1 letter and 1 number";
    }
    return nextErrors;
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setFormError("");
    const nextErrors = validate();
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) return;

    setLoading(true);
    try {
      await registerPatient({
        name: form.name.trim(),
        email: form.email.trim(),
        phone: form.phone.trim(),
        password: form.password,
        ...(form.dateOfBirth && { date_of_birth: form.dateOfBirth }),
      });

      // Automatically sign in the newly created patient so /call receives a valid JWT.
      try {
        await login({ email: form.email.trim(), password: form.password });
        add({
          title: "Account created",
          message: `Welcome to Dentora, ${form.name.trim()}!`,
          variant: "success",
          duration: 4500,
        });
        navigate("/call", { replace: true });
      } catch (_loginErr) {
        add({
          title: "Account created",
          message: "Your patient account is ready. Please sign in.",
          variant: "success",
          duration: 5000,
        });
        navigate("/login", { replace: true });
      }
    } catch (err) {
      const msg = err.message || "Registration failed. Please check your details.";
      setFormError(msg);
      add({
        title: "Registration failed",
        message: msg,
        variant: "danger",
        duration: 6000,
      });
    } finally {
      setLoading(false);
    }
  };

  const updateField = (key) => (e) => {
    setForm((prev) => ({ ...prev, [key]: e.target.value }));
    if (errors[key]) setErrors((prev) => ({ ...prev, [key]: "" }));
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

        <div className="max-w-md space-y-5">
          <h1 className="m-0 font-display text-3xl font-bold leading-tight tracking-[-0.02em]">
            Book dental visits without phone hold music.
          </h1>
          <p className="m-0 text-sm leading-relaxed text-white/80">
            Create your patient account to check dentist availability, receive confirmed booking references, and reschedule or cancel anytime.
          </p>
          <ul className="m-0 flex list-none flex-col gap-3 p-0 text-xs text-white/90">
            <li className="flex items-center gap-2.5">
              <CheckCircle2 size={15} className="shrink-0" />
              Atomic patient profile &amp; Argon2-hashed credentials
            </li>
            <li className="flex items-center gap-2.5">
              <CheckCircle2 size={15} className="shrink-0" />
              Strict ownership protection on all your appointments
            </li>
            <li className="flex items-center gap-2.5">
              <CheckCircle2 size={15} className="shrink-0" />
              <span>
                Instant confirmation references (<code className="rounded bg-white/15 px-1.5 py-0.5 font-mono text-[0.6875rem]">DCL-...</code>)
              </span>
            </li>
          </ul>
        </div>

        <p className="m-0 text-xs text-white/65">
          Receptionist only · No medical diagnosis or prescription
        </p>
      </aside>

      {/* Right Form Panel */}
      <main className="flex min-h-screen flex-col items-center justify-center px-4 py-10 sm:px-6 lg:col-span-7">
        <div ref={cardRef} className="w-full max-w-[460px]">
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
                <UserPlus size={12} />
                Patient Registration
              </span>
              <h2 className="mt-3 mb-0 font-display text-2xl font-bold tracking-[-0.02em] text-ink">
                Create your account
              </h2>
              <p className="mt-1.5 mb-0 text-sm text-muted">
                Join Dentora to schedule and manage your clinic appointments.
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
              <Field label="Full name" htmlFor="reg-name" required error={errors.name}>
                <Input
                  id="reg-name"
                  type="text"
                  placeholder="Amit Sharma"
                  value={form.name}
                  onChange={updateField("name")}
                  autoComplete="name"
                />
              </Field>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Field label="Email address" htmlFor="reg-email" required error={errors.email}>
                  <Input
                    id="reg-email"
                    type="email"
                    placeholder="you@example.com"
                    value={form.email}
                    onChange={updateField("email")}
                    autoComplete="email"
                  />
                </Field>

                <Field label="Phone number" htmlFor="reg-phone" required error={errors.phone}>
                  <Input
                    id="reg-phone"
                    type="tel"
                    placeholder="+91 98765 43210"
                    value={form.phone}
                    onChange={updateField("phone")}
                    autoComplete="tel"
                  />
                </Field>
              </div>

              <Field
                label="Date of birth"
                htmlFor="reg-date-of-birth"
                error={errors.dateOfBirth}
                hint="Optional. Used to verify your identity when you manage appointments by voice."
              >
                <Input
                  id="reg-date-of-birth"
                  type="date"
                  value={form.dateOfBirth}
                  onChange={updateField("dateOfBirth")}
                  autoComplete="bday"
                />
              </Field>

              <Field
                label="Password"
                htmlFor="reg-password"
                required
                error={errors.password}
                hint="Minimum 8 characters with at least 1 letter and 1 number."
              >
                <div className="relative">
                  <Input
                    id="reg-password"
                    type={showPassword ? "text" : "password"}
                    placeholder="Create a strong password"
                    value={form.password}
                    onChange={updateField("password")}
                    error={errors.password}
                    autoComplete="new-password"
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
                Create patient account
              </Button>
            </form>

            <div className="mt-6 border-t border-border pt-5 text-center text-sm text-muted">
              Already have an account?{" "}
              <Link to="/login" className="font-semibold text-primary hover:underline">
                Sign in
              </Link>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}

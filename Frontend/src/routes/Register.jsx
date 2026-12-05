import React, { useEffect, useRef, useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  Eye,
  EyeOff,
  LockKeyhole,
  MailCheck,
  ShieldCheck,
  UserRoundPlus,
} from "lucide-react";
import {
  isAuthenticated,
  login,
  registerPatient,
  requestRegistrationOtp,
  verifyRegistrationOtp,
} from "../auth";
import { DentoraLogo } from "../components/brand/DentoraLogo";
import { Button } from "../components/ui/Button";
import { Field } from "../components/ui/Field";
import { Input } from "../components/ui/Input";
import { gsap, prefersReducedMotion } from "../lib/motion";

const STAGES = ["Your details", "Verify email", "Password", "Complete"];
const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

function passwordQuality(password) {
  if (!password) return 0;
  let score = 0;
  if (password.length >= 8) score += 1;
  if (/[a-z]/.test(password) && /[A-Z]/.test(password)) score += 1;
  if (/\d/.test(password)) score += 1;
  if (/[^a-zA-Z0-9]/.test(password)) score += 1;
  return score;
}

export default function Register() {
  const [form, setForm] = useState({ name: "", email: "", phone: "", password: "", confirmPassword: "", dateOfBirth: "" });
  const [step, setStep] = useState(1);
  const [otp, setOtp] = useState(["", "", "", "", "", ""]);
  const [verificationToken, setVerificationToken] = useState("");
  const [countdown, setCountdown] = useState(0);
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmation, setShowConfirmation] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [canContinue, setCanContinue] = useState(true);
  const [errors, setErrors] = useState({});
  const panelRef = useRef(null);
  const otpRefs = useRef([]);
  const navigate = useNavigate();

  useEffect(() => {
    if (!countdown) return undefined;
    const timer = window.setTimeout(() => setCountdown((value) => Math.max(0, value - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [countdown]);

  useEffect(() => {
    if (!panelRef.current || prefersReducedMotion()) return;
    gsap.fromTo(panelRef.current, { opacity: 0, x: 10 }, {
      opacity: 1,
      x: 0,
      duration: 0.24,
      ease: "power2.out",
      clearProps: "transform,opacity",
    });
  }, [step]);

  useEffect(() => {
    if (step === 2) otpRefs.current[0]?.focus();
  }, [step]);

  const updateField = (key) => (event) => {
    const value = event.target.value;
    if (key === "email" && value.trim().toLowerCase() !== form.email.trim().toLowerCase()) {
      setVerificationToken("");
      setOtp(["", "", "", "", "", ""]);
      setCountdown(0);
    }
    setForm((current) => ({ ...current, [key]: value }));
    setErrors((current) => ({ ...current, [key]: "", confirmPassword: key === "password" ? "" : current.confirmPassword }));
    setError("");
    setNotice("");
  };

  const validatePersonal = () => {
    const next = {};
    if (!form.name.trim()) next.name = "Enter your full name.";
    if (!form.email.trim()) next.email = "Enter your email address.";
    else if (!EMAIL_PATTERN.test(form.email.trim())) next.email = "Enter a valid email address.";
    const digits = form.phone.replace(/\D/g, "");
    if (!form.phone.trim()) next.phone = "Enter a phone number for appointment updates.";
    else if (digits.length < 6 || digits.length > 15) next.phone = "Use a phone number with 6 to 15 digits.";
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const sendCode = async ({ firstRequest = false } = {}) => {
    if (firstRequest && !validatePersonal()) return;
    setLoading(true);
    setError("");
    setNotice("");
    try {
      await requestRegistrationOtp(form.email.trim());
      setOtp(["", "", "", "", "", ""]);
      setVerificationToken("");
      setCountdown(60);
      setNotice(`A verification code was sent to ${form.email.trim()}. Check your inbox and spam folder.`);
      setStep(2);
    } catch (err) {
      setError(err.message || "We couldn’t send the email. Check the address and try again.");
    } finally {
      setLoading(false);
    }
  };

  const setOtpDigit = (index, raw) => {
    const digits = raw.replace(/\D/g, "");
    if (!digits) {
      setOtp((current) => current.map((digit, i) => (i === index ? "" : digit)));
      return;
    }
    const next = [...otp];
    digits.slice(0, 6 - index).split("").forEach((digit, offset) => { next[index + offset] = digit; });
    setOtp(next);
    setError("");
    otpRefs.current[Math.min(index + digits.length, 5)]?.focus();
  };

  const handleOtpKeyDown = (index, event) => {
    if (event.key === "Backspace" && !otp[index] && index > 0) otpRefs.current[index - 1]?.focus();
    if (event.key === "ArrowLeft" && index > 0) otpRefs.current[index - 1]?.focus();
    if (event.key === "ArrowRight" && index < 5) otpRefs.current[index + 1]?.focus();
  };

  const handleOtpPaste = (event) => {
    const pasted = event.clipboardData.getData("text").replace(/\D/g, "").slice(0, 6);
    if (!pasted) return;
    event.preventDefault();
    const next = Array(6).fill("");
    pasted.split("").forEach((digit, index) => { next[index] = digit; });
    setOtp(next);
    otpRefs.current[Math.min(pasted.length, 5)]?.focus();
  };

  const verifyCode = async () => {
    const code = otp.join("");
    if (!/^\d{6}$/.test(code)) {
      setError("Enter all six digits from the verification email.");
      return;
    }
    setLoading(true);
    setError("");
    try {
      const result = await verifyRegistrationOtp(form.email.trim(), code);
      if (!result?.verification_token) throw new Error("Verification did not complete. Please request a new code.");
      setVerificationToken(result.verification_token);
      setNotice("Email verified. Continue by creating a password.");
      setStep(3);
    } catch (err) {
      setError(err.message || "That code is incorrect or expired. Request a new one and try again.");
    } finally {
      setLoading(false);
    }
  };

  const validatePassword = () => {
    const next = {};
    if (form.password.length < 8 || !/[a-zA-Z]/.test(form.password) || !/\d/.test(form.password)) {
      next.password = "Use at least 8 characters with a letter and a number.";
    }
    if (!form.confirmPassword) next.confirmPassword = "Confirm your password.";
    else if (form.confirmPassword !== form.password) next.confirmPassword = "These passwords don’t match.";
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const createAccount = async (event) => {
    event.preventDefault();
    setError("");
    if (!verificationToken) {
      setError("Verify your email before creating your account.");
      setStep(2);
      return;
    }
    if (!validatePassword()) return;
    setLoading(true);
    try {
      await registerPatient({
        name: form.name.trim(),
        email: form.email.trim(),
        phone: form.phone.trim(),
        password: form.password,
        verification_token: verificationToken,
        ...(form.dateOfBirth && { date_of_birth: form.dateOfBirth }),
      });
      try {
        await login({ email: form.email.trim(), password: form.password });
        setCanContinue(true);
      } catch (_loginError) {
        setCanContinue(false);
      }
      setStep(4);
    } catch (err) {
      setError(err.message || "We couldn’t create your account. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  const goBackToDetails = () => {
    setStep(1);
    setVerificationToken("");
    setOtp(["", "", "", "", "", ""]);
    setNotice("");
    setError("");
  };

  if (isAuthenticated() && step !== 4) return <Navigate to="/dashboard" replace />;

  return (
    <main className="min-h-screen overflow-x-hidden bg-[#F5F8F7] text-ink lg:grid lg:grid-cols-[minmax(320px,0.9fr)_1.1fr]">
      <aside className="relative hidden min-h-screen flex-col justify-between overflow-hidden bg-[#0E7C7B] px-10 py-10 text-white lg:flex xl:px-16 xl:py-12">
        <div className="pointer-events-none absolute -right-32 top-1/4 h-[28rem] w-[28rem] rounded-full border border-white/10" />
        <div className="pointer-events-none absolute -right-16 top-[31%] h-[19rem] w-[19rem] rounded-full border border-white/10" />
        <Link to="/" className="relative inline-flex w-fit items-center gap-2 text-sm font-medium text-white/75 transition hover:text-white">
          <ArrowLeft size={16} /> Dentora home
        </Link>
        <div className="relative max-w-lg">
          <DentoraLogo size="large" variant="light" tagline />
          <div className="mt-16 max-w-md">
            <span className="mb-5 inline-flex h-12 w-12 items-center justify-center rounded-2xl border border-white/20 bg-white/10">
              <ShieldCheck size={23} strokeWidth={1.6} />
            </span>
            <h1 className="m-0 font-display text-4xl font-semibold leading-[1.12] tracking-[-0.035em] xl:text-5xl">
              Care that fits your life.
            </h1>
            <p className="mt-5 max-w-sm text-base leading-7 text-white/75">
              Set up your patient account to find care, book a visit, and keep your appointments in one place.
            </p>
          </div>
        </div>
        <p className="relative m-0 text-xs tracking-wide text-white/60">A simpler way to take care of your smile.</p>
      </aside>

      <section className="flex min-h-screen flex-col px-4 py-6 sm:px-8 sm:py-10 lg:items-center lg:justify-center lg:px-12">
        <div className="mx-auto flex w-full max-w-[520px] flex-1 flex-col lg:flex-none">
          <header className="mb-9 flex items-center justify-between lg:mb-10">
            <Link to="/" className="inline-flex items-center gap-2 text-sm font-medium text-muted transition hover:text-ink lg:hidden">
              <ArrowLeft size={16} /> Home
            </Link>
            <div className="lg:hidden"><DentoraLogo size="small" tagline /></div>
            <p className="m-0 ml-auto text-sm text-muted">Already a member? <Link to="/login" className="font-semibold text-[#0E7C7B] hover:underline">Sign in</Link></p>
          </header>

          <div className="mb-8" aria-label={`Registration progress, step ${step} of 4`}>
            <div className="mb-3 flex items-center justify-between text-xs font-semibold">
              <span className="text-[#0E7C7B]">STEP 0{step} <span className="font-normal text-muted">/ 04</span></span>
              <span className="text-muted">{STAGES[step - 1]}</span>
            </div>
            <div className="grid grid-cols-4 gap-2" role="list">
              {STAGES.map((label, index) => (
                <div key={label} role="listitem" aria-label={`${label}${index + 1 < step ? ", complete" : index + 1 === step ? ", current step" : ""}`}>
                  <div className={`h-1.5 rounded-full transition-colors duration-200 ${index + 1 <= step ? "bg-[#0E7C7B]" : "bg-[#DDE6E3]"}`} />
                </div>
              ))}
            </div>
          </div>

          <div ref={panelRef} className="min-h-[390px] rounded-[24px] border border-[#E4EBE8] bg-white px-5 py-7 shadow-[0_18px_55px_rgba(26,55,50,0.07)] sm:px-9 sm:py-9">
            {error && <div role="alert" className="mb-5 rounded-xl border border-danger/20 bg-danger-soft px-4 py-3 text-sm text-danger">{error}</div>}
            {notice && <div role="status" className="mb-5 rounded-xl border border-[#D4EAE5] bg-[#F0F8F6] px-4 py-3 text-sm text-[#176D68]">{notice}</div>}

            {step === 1 && (
              <form onSubmit={(event) => { event.preventDefault(); sendCode({ firstRequest: true }); }} noValidate>
                <StepHeading eyebrow="WELCOME TO DENTORA" title="Let’s get to know you" description="Start with a few details so we can set up your patient account." icon={<UserRoundPlus size={18} />} />
                <div className="mt-7 flex flex-col gap-5">
                  <Field label="Full name" htmlFor="reg-name" required error={errors.name}>
                    <Input id="reg-name" autoComplete="name" placeholder="Your name" value={form.name} onChange={updateField("name")} />
                  </Field>
                  <Field label="Email address" htmlFor="reg-email" required error={errors.email}>
                    <Input id="reg-email" type="email" autoComplete="email" placeholder="you@example.com" value={form.email} onChange={updateField("email")} />
                  </Field>
                  <Field label="Phone number" htmlFor="reg-phone" required error={errors.phone} hint="Used for appointment updates from your clinic.">
                    <Input id="reg-phone" type="tel" autoComplete="tel" placeholder="+91 98765 43210" value={form.phone} onChange={updateField("phone")} />
                  </Field>
                  <Field label="Date of birth" htmlFor="reg-date-of-birth" error={errors.dateOfBirth} hint="Optional. Used to verify your identity when you manage appointments by voice.">
                    <Input id="reg-date-of-birth" type="date" autoComplete="bday" value={form.dateOfBirth} onChange={updateField("dateOfBirth")} />
                  </Field>
                  <Button type="submit" loading={loading} className="mt-1 w-full" size="lg">Continue to email verification <ArrowRight size={17} /></Button>
                </div>
              </form>
            )}

            {step === 2 && (
              <div>
                <StepHeading eyebrow="EMAIL VERIFICATION" title="Check your inbox" description="Enter the six-digit code we sent to your email." icon={<MailCheck size={18} />} />
                <p className="mb-0 mt-7 text-sm text-muted">Verifying <strong className="font-semibold text-ink">{form.email}</strong> <button type="button" onClick={goBackToDetails} className="ml-1 font-semibold text-[#0E7C7B] underline-offset-4 hover:underline">Change</button></p>
                <div className="mt-5 flex justify-between gap-2 sm:gap-3" aria-label="Six digit verification code">
                  {otp.map((digit, index) => (
                    <Input
                      key={index}
                      ref={(element) => { otpRefs.current[index] = element; }}
                      aria-label={`Verification digit ${index + 1}`}
                      inputMode="numeric"
                      autoComplete={index === 0 ? "one-time-code" : "off"}
                      maxLength={index === 0 ? 6 : 1}
                      value={digit}
                      onChange={(event) => setOtpDigit(index, event.target.value)}
                      onKeyDown={(event) => handleOtpKeyDown(index, event)}
                      onPaste={handleOtpPaste}
                      className="!min-h-[54px] !w-full !px-0 text-center font-display text-xl font-semibold tabular-nums sm:!min-h-[60px] sm:text-2xl"
                    />
                  ))}
                </div>
                <div className="mt-5 flex min-h-6 items-center justify-between text-sm">
                  <span className="text-muted">Didn’t get the email?</span>
                  <button type="button" onClick={() => sendCode()} disabled={countdown > 0 || loading} className="font-semibold text-[#0E7C7B] disabled:cursor-not-allowed disabled:text-muted">
                    {countdown > 0 ? `Resend in ${countdown}s` : "Resend code"}
                  </button>
                </div>
                <div className="mt-7 flex flex-col-reverse gap-3 sm:flex-row sm:items-center sm:justify-between">
                  <button type="button" onClick={goBackToDetails} disabled={loading} className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-3 text-sm font-semibold text-muted transition hover:bg-[#F5F8F7] hover:text-ink disabled:opacity-50"><ArrowLeft size={16} /> Back</button>
                  <Button type="button" loading={loading} onClick={verifyCode} className="sm:min-w-40" size="lg">Verify email <ArrowRight size={17} /></Button>
                </div>
              </div>
            )}

            {step === 3 && (
              <form onSubmit={createAccount} noValidate>
                <StepHeading eyebrow="ALMOST THERE" title="Create a password" description="Choose a password to keep your account secure." icon={<LockKeyhole size={18} />} />
                <div className="mt-7 flex flex-col gap-5">
                  <Field label="Password" htmlFor="reg-password" required error={errors.password} hint="At least 8 characters, including a letter and a number.">
                    <div className="relative">
                      <Input id="reg-password" type={showPassword ? "text" : "password"} autoComplete="new-password" placeholder="Create a password" value={form.password} onChange={updateField("password")} className="pr-12" />
                      <button type="button" onClick={() => setShowPassword((value) => !value)} aria-label={showPassword ? "Hide password" : "Show password"} className="absolute right-2 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-lg text-muted hover:bg-[#F3F7F5] hover:text-ink">{showPassword ? <EyeOff size={17} /> : <Eye size={17} />}</button>
                    </div>
                    <PasswordStrength score={passwordQuality(form.password)} />
                  </Field>
                  <Field label="Confirm password" htmlFor="reg-confirm-password" required error={errors.confirmPassword}>
                    <div className="relative">
                      <Input id="reg-confirm-password" type={showConfirmation ? "text" : "password"} autoComplete="new-password" placeholder="Enter your password again" value={form.confirmPassword} onChange={updateField("confirmPassword")} className="pr-12" />
                      <button type="button" onClick={() => setShowConfirmation((value) => !value)} aria-label={showConfirmation ? "Hide confirmation password" : "Show confirmation password"} className="absolute right-2 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-lg text-muted hover:bg-[#F3F7F5] hover:text-ink">{showConfirmation ? <EyeOff size={17} /> : <Eye size={17} />}</button>
                    </div>
                  </Field>
                  <div className="mt-1 flex flex-col-reverse gap-3 sm:flex-row sm:items-center sm:justify-between">
                    <button type="button" onClick={() => { setStep(2); setError(""); setNotice(""); }} disabled={loading} className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-3 text-sm font-semibold text-muted transition hover:bg-[#F5F8F7] hover:text-ink disabled:opacity-50"><ArrowLeft size={16} /> Back</button>
                    <Button type="submit" loading={loading} disabled={!verificationToken} className="sm:min-w-44" size="lg">Create account <ArrowRight size={17} /></Button>
                  </div>
                </div>
              </form>
            )}

            {step === 4 && (
              <div className="flex min-h-[330px] flex-col items-center justify-center text-center">
                <span className="mb-6 inline-flex h-[68px] w-[68px] items-center justify-center rounded-full bg-[#E7F4F0] text-[#0E7C7B]" aria-hidden="true">
                  <CheckCircle2 size={38} strokeWidth={1.7} />
                </span>
                <p className="mb-2 mt-0 text-xs font-bold tracking-[0.16em] text-[#0E7C7B]">ACCOUNT READY</p>
                <h1 className="m-0 font-display text-3xl font-semibold tracking-[-0.035em] text-ink">Welcome to Dentora, {form.name.trim().split(/\s+/)[0]}.</h1>
                <p className="mb-0 mt-3 max-w-sm text-sm leading-6 text-muted">Your patient account has been created. You’re ready to find care and manage your appointments.</p>
                <Button type="button" onClick={() => navigate(canContinue ? "/dashboard" : "/login", { replace: true })} className="mt-8 w-full sm:w-auto sm:min-w-56" size="lg">
                  {canContinue ? "Continue to your dashboard" : "Sign in to continue"} <ArrowRight size={17} />
                </Button>
                {!canContinue && <p className="mb-0 mt-3 text-xs text-muted">Your account is created. Sign in to start your session.</p>}
              </div>
            )}
          </div>

          <footer className="mt-6 flex items-center justify-center gap-2 text-xs text-muted">
            <Check size={14} className="text-[#0E7C7B]" /> Your information is protected and used to manage your care.
          </footer>
        </div>
      </section>
    </main>
  );
}

function StepHeading({ eyebrow, title, description, icon }) {
  return (
    <div>
      <span className="mb-5 inline-flex h-10 w-10 items-center justify-center rounded-xl bg-[#EAF5F2] text-[#0E7C7B]">{icon}</span>
      <p className="mb-2 mt-0 text-[0.68rem] font-bold tracking-[0.15em] text-[#0E7C7B]">{eyebrow}</p>
      <h1 className="m-0 font-display text-[1.75rem] font-semibold leading-tight tracking-[-0.035em] text-ink sm:text-[2rem]">{title}</h1>
      <p className="mb-0 mt-2 max-w-md text-sm leading-6 text-muted">{description}</p>
    </div>
  );
}

function PasswordStrength({ score }) {
  const labels = ["", "Getting started", "Fair", "Good", "Strong"];
  const color = score <= 1 ? "bg-[#D88946]" : score === 2 ? "bg-[#C9A442]" : "bg-[#0E7C7B]";
  return (
    <div className="mt-2" aria-live="polite">
      <div className="grid grid-cols-4 gap-1.5" aria-hidden="true">
        {[1, 2, 3, 4].map((segment) => <span key={segment} className={`h-1 rounded-full ${score >= segment ? color : "bg-[#E7ECEA]"}`} />)}
      </div>
      {score > 0 && <p className="mb-0 mt-1.5 text-xs text-muted">{labels[score]}</p>}
    </div>
  );
}

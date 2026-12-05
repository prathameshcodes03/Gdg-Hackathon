import React, { useState } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { LogOut, Menu, Phone, ShieldCheck, X, ArrowRight } from "lucide-react";
import { isAuthenticated, logout } from "../../auth";
import { DentoraLogo } from "../brand/DentoraLogo";
import { useToast } from "../ui/Toast";
import ProfileAvatar from "../brand/ProfileAvatar";
import { useProfile } from "../../auth/ProfileContext";

const NAV_ITEMS = [
  { label: "How it works", hash: "#how-it-works" },
  { label: "Capabilities", hash: "#capabilities" },
  { label: "Booking flow", hash: "#workflow" },
  { label: "Clinic info", hash: "#clinic-info" },
];

export default function Header() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const auth = isAuthenticated();
  const navigate = useNavigate();
  const location = useLocation();
  const { add } = useToast();
  const { profile, user } = useProfile();
  const role = profile?.role || user?.role;

  const handleSectionClick = (hash) => {
    setMobileOpen(false);
    if (location.pathname !== "/") {
      navigate(`/${hash}`);
      return;
    }
    const id = hash.replace(/^#/, "");
    const el = document.getElementById(id);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  };

  const handleLogout = () => {
    logout();
    setMobileOpen(false);
    add({ title: "Signed out", message: "Your session has been cleared.", duration: 3500 });
    navigate("/", { replace: true });
  };

  const portalPath = role === "DOCTOR" ? "/doctor/dashboard" : role === "ADMIN" ? "/admin/dashboard" : "/dashboard";
  const portalLabel = role === "DOCTOR" ? "Doctor Portal" : role === "ADMIN" ? "Admin Portal" : "Patient Dashboard";

  return (
    <header className="sticky top-0 z-50 border-b border-border/80 bg-surface/90 backdrop-blur-md" aria-label="Site header">
      <div className="mx-auto flex h-16 max-w-[1360px] items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
        <NavLink
          to="/"
          onClick={() => setMobileOpen(false)}
          className="inline-flex items-center no-underline focus-visible:rounded-xl"
          end
        >
          <DentoraLogo size="small" />
        </NavLink>

        {/* Desktop navigation */}
        <nav className="hidden items-center gap-1 md:flex" aria-label="Primary">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.hash}
              type="button"
              onClick={() => handleSectionClick(item.hash)}
              className="rounded-lg px-3 py-2 text-sm font-medium text-muted transition-colors hover:bg-surface-soft hover:text-ink"
            >
              {item.label}
            </button>
          ))}
        </nav>

        {/* Desktop actions */}
        <div className="hidden items-center gap-2.5 md:flex">
          {auth ? (
            <>
              <NavLink to={portalPath} className="btn btn-ghost btn-sm">
                {portalLabel}
              </NavLink>
              <NavLink to="/profile" className="inline-flex items-center gap-2 rounded-xl px-2 py-1.5 text-sm font-semibold text-ink transition-colors hover:bg-surface-soft" aria-label="My profile">
                <ProfileAvatar profile={profile} />
                <span className="hidden lg:inline">Profile</span>
              </NavLink>
              {role === "ADMIN" && (
                <NavLink to="/staff/handoffs" className="btn btn-secondary btn-sm">
                  <ShieldCheck size={15} />
                  Staff Console
                </NavLink>
              )}
              <button type="button" className="btn btn-secondary btn-sm" onClick={handleLogout}>
                <LogOut size={15} />
                Sign out
              </button>
            </>
          ) : (
            <>
              <NavLink to="/login" className="btn btn-ghost btn-sm" end>
                Sign in
              </NavLink>
              <NavLink to="/call" className="btn btn-primary btn-sm" end>
                <Phone size={15} />
                Talk to us
              </NavLink>
            </>
          )}
        </div>

        {/* Mobile menu button */}
        <button
          type="button"
          className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-border bg-surface text-ink transition-colors hover:bg-surface-soft md:hidden"
          onClick={() => setMobileOpen((prev) => !prev)}
          aria-expanded={mobileOpen}
          aria-label={mobileOpen ? "Close menu" : "Open menu"}
        >
          {mobileOpen ? <X size={20} /> : <Menu size={20} />}
        </button>
      </div>

      {/* Mobile navigation drawer */}
      {mobileOpen && (
        <div className="border-t border-border bg-surface px-4 pb-5 pt-3 shadow-[var(--shadow-md)] md:hidden">
          <div className="mb-3 flex items-center justify-between rounded-xl bg-surface-soft/70 px-3 py-2.5">
            <DentoraLogo size="small" tagline />
          </div>
          <nav className="flex flex-col gap-1" aria-label="Mobile navigation">
            {NAV_ITEMS.map((item) => (
              <button
                key={item.hash}
                type="button"
                onClick={() => handleSectionClick(item.hash)}
                className="flex min-h-[44px] items-center justify-between rounded-xl px-3 text-left text-sm font-medium text-ink transition-colors hover:bg-surface-soft"
              >
                <span>{item.label}</span>
                <ArrowRight size={15} className="text-muted" />
              </button>
            ))}
          </nav>
          <div className="mt-4 flex flex-col gap-2 border-t border-border pt-4">
            {auth ? (
              <>
                <NavLink
                  to="/profile"
                  onClick={() => setMobileOpen(false)}
                  className="btn btn-secondary btn-block"
                >
                  <ProfileAvatar profile={profile} />
                  My profile
                </NavLink>
                <NavLink
                  to={portalPath}
                  onClick={() => setMobileOpen(false)}
                  className="btn btn-primary btn-block"
                >
                  {portalLabel}
                </NavLink>
                {role === "ADMIN" && (
                  <NavLink
                    to="/staff/handoffs"
                    onClick={() => setMobileOpen(false)}
                    className="btn btn-secondary btn-block"
                  >
                    <ShieldCheck size={16} />
                    Staff Console
                  </NavLink>
                )}
                <button type="button" className="btn btn-ghost btn-block" onClick={handleLogout}>
                  <LogOut size={16} />
                  Sign out
                </button>
              </>
            ) : (
              <>
                <NavLink
                  to="/call"
                  onClick={() => setMobileOpen(false)}
                  className="btn btn-primary btn-block"
                  end
                >
                  <Phone size={16} />
                  Talk to us
                </NavLink>
                <NavLink
                  to="/login"
                  onClick={() => setMobileOpen(false)}
                  className="btn btn-secondary btn-block"
                  end
                >
                  Sign in / Staff access
                </NavLink>
              </>
            )}
          </div>
        </div>
      )}
    </header>
  );
}

import React from "react";
import { NavLink } from "react-router-dom";
import { ShieldAlert } from "lucide-react";
import { DentoraLogo } from "../brand/DentoraLogo";

export default function Footer() {
  return (
    <footer className="mt-auto border-t border-border bg-surface">
      <div className="mx-auto max-w-[1360px] px-4 py-12 sm:px-6 lg:px-8">
        <div className="grid grid-cols-1 gap-8 md:grid-cols-12">
          <div className="md:col-span-5">
            <DentoraLogo size="small" tagline />
            <p className="mt-4 max-w-sm text-sm leading-relaxed text-muted">
              AI-assisted front-desk receptionist for modern dental clinics. Built for deterministic slot verification, clean patient self-service, and instant staff visibility.
            </p>
          </div>

          <div className="grid grid-cols-2 gap-8 sm:grid-cols-3 md:col-span-7">
            <div>
              <h4 className="m-0 text-xs font-semibold uppercase tracking-wider text-ink">
                Platform
              </h4>
              <ul className="mt-3 flex list-none flex-col gap-2.5 p-0 text-sm text-muted">
                <li>
                  <a href="/#how-it-works" className="text-muted transition-colors hover:text-primary">
                    How it works
                  </a>
                </li>
                <li>
                  <a href="/#capabilities" className="text-muted transition-colors hover:text-primary">
                    Capabilities
                  </a>
                </li>
                <li>
                  <a href="/#workflow" className="text-muted transition-colors hover:text-primary">
                    Booking workflow
                  </a>
                </li>
                <li>
                  <a href="/#clinic-info" className="text-muted transition-colors hover:text-primary">
                    Clinic info
                  </a>
                </li>
              </ul>
            </div>

            <div>
              <h4 className="m-0 text-xs font-semibold uppercase tracking-wider text-ink">
                Access
              </h4>
              <ul className="mt-3 flex list-none flex-col gap-2.5 p-0 text-sm">
                <li>
                  <NavLink to="/call" className="text-muted transition-colors hover:text-primary">
                    Patient Receptionist
                  </NavLink>
                </li>
                <li>
                  <NavLink to="/login" className="text-muted transition-colors hover:text-primary">
                    Sign in
                  </NavLink>
                </li>
                <li>
                  <NavLink to="/register" className="text-muted transition-colors hover:text-primary">
                    Create account
                  </NavLink>
                </li>
                <li>
                  <NavLink to="/staff/handoffs" className="text-muted transition-colors hover:text-primary">
                    Staff Console
                  </NavLink>
                </li>
              </ul>
            </div>

            <div className="col-span-2 sm:col-span-1">
              <h4 className="m-0 text-xs font-semibold uppercase tracking-wider text-ink">
                Scope Notice
              </h4>
              <div className="mt-3 rounded-xl border border-border bg-surface-soft/70 p-3 text-xs leading-relaxed text-muted">
                <div className="mb-1 inline-flex items-center gap-1.5 font-semibold text-ink">
                  <ShieldAlert size={13} className="text-primary" />
                  Receptionist Only
                </div>
                <p className="m-0">
                  Handles scheduling and clinic info only. Never diagnoses conditions, recommends treatments, or prescribes medication.
                </p>
              </div>
            </div>
          </div>
        </div>

        <div className="mt-10 flex flex-col items-start justify-between gap-3 border-t border-border pt-6 text-xs text-muted sm:flex-row sm:items-center">
          <p className="m-0">Dentora Dental Receptionist Platform</p>
          <p className="m-0">PostgreSQL-verified scheduling · JWT + Argon2 secured</p>
        </div>
      </div>
    </footer>
  );
}

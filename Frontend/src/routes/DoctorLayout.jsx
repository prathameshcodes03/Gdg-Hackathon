import React from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { CalendarDays, ClipboardList, LayoutDashboard, LogOut, UserRound } from "lucide-react";
import { logout } from "../auth";
import { useProfile } from "../auth/ProfileContext";
import { DentoraLogo } from "../components/brand/DentoraLogo";
import ProfileAvatar from "../components/brand/ProfileAvatar";
import { useToast } from "../components/ui/Toast";

const ITEMS = [
  { to: "/doctor/dashboard", label: "Overview", icon: LayoutDashboard },
  { to: "/doctor/appointments", label: "Appointments", icon: ClipboardList },
  { to: "/doctor/schedule", label: "My schedule", icon: CalendarDays },
  { to: "/doctor/profile", label: "My profile", icon: UserRound },
];

export default function DoctorLayout() {
  const { user, profile } = useProfile();
  const navigate = useNavigate();
  const { add } = useToast();
  const signOut = () => {
    logout();
    add({ title: "Signed out", message: "Your session has been cleared.", duration: 3500 });
    navigate("/", { replace: true });
  };
  return (
    <div className="min-h-screen bg-[#F5F8F7] lg:grid lg:grid-cols-[250px_minmax(0,1fr)]">
      <aside className="hidden border-r border-border bg-white lg:flex lg:flex-col">
        <NavLink to="/doctor/dashboard" className="flex h-16 items-center border-b border-border px-5"><DentoraLogo size="small" /></NavLink>
        <div className="p-4">
          <p className="mb-2 mt-1 px-3 text-[0.68rem] font-bold uppercase tracking-[0.15em] text-muted">Doctor portal</p>
          <nav className="flex flex-col gap-1" aria-label="Doctor navigation">
            {ITEMS.map(({ to, label, icon: Icon }) => (
              <NavLink key={to} to={to} className={({ isActive }) => `flex min-h-11 items-center gap-3 rounded-xl px-3 text-sm font-semibold transition ${isActive ? "bg-[#EAF5F2] text-[#0E7C7B]" : "text-muted hover:bg-[#F5F8F7] hover:text-ink"}`}>
                <Icon size={17} />{label}
              </NavLink>
            ))}
          </nav>
        </div>
        <div className="mt-auto border-t border-border p-4">
          <NavLink to="/doctor/profile" className="flex items-center gap-3 rounded-xl p-2 hover:bg-[#F5F8F7]">
            <ProfileAvatar profile={profile || user} />
            <span className="min-w-0"><span className="block truncate text-sm font-semibold text-ink">{profile?.full_name || user?.full_name || "Doctor"}</span><span className="block text-xs text-muted">Doctor</span></span>
          </NavLink>
          <button type="button" onClick={signOut} className="mt-2 flex min-h-10 w-full items-center gap-2 rounded-xl px-3 text-sm font-semibold text-muted hover:bg-[#F5F8F7] hover:text-ink"><LogOut size={16} />Sign out</button>
        </div>
      </aside>

      <div className="min-w-0">
        <header className="sticky top-0 z-20 border-b border-border bg-white/95 px-4 py-3 backdrop-blur sm:px-6 lg:hidden">
          <div className="flex items-center justify-between"><DentoraLogo size="small" /><ProfileAvatar profile={profile || user} /></div>
          <nav className="mt-3 flex gap-2 overflow-x-auto pb-1" aria-label="Doctor navigation">
            {ITEMS.map(({ to, label, icon: Icon }) => <NavLink key={to} to={to} className={({ isActive }) => `flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-xs font-semibold ${isActive ? "bg-[#EAF5F2] text-[#0E7C7B]" : "bg-[#F5F8F7] text-muted"}`}><Icon size={15} />{label}</NavLink>)}
          </nav>
          <button type="button" onClick={signOut} className="mt-1 min-h-9 text-xs font-semibold text-muted"><LogOut className="mr-1 inline" size={14} />Sign out</button>
        </header>
        <main className="mx-auto w-full max-w-[1280px] p-4 sm:p-6 lg:p-9"><Outlet /></main>
      </div>
    </div>
  );
}

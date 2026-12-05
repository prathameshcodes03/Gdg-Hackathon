import React, { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
  BarChart3,
  CalendarDays,
  ClipboardList,
  LogOut,
  LayoutDashboard,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Phone,
  PhoneIncoming,
  X,
} from "lucide-react";
import { getCurrentUser, logout } from "../auth";
import { DentoraLogo } from "../components/brand/DentoraLogo";
import { StatusChip } from "../components/ui/StatusChip";
import { useToast } from "../components/ui/Toast";
import ProfileAvatar from "../components/brand/ProfileAvatar";
import { useProfile } from "../auth/ProfileContext";

const STAFF_ROUTES = [
  { path: "/staff/handoffs", label: "Handoffs", icon: PhoneIncoming },
  { path: "/staff/appointments", label: "Appointments", icon: CalendarDays },
  { path: "/staff/calls", label: "Call history", icon: ClipboardList },
  { path: "/staff/analytics", label: "Analytics", icon: BarChart3 },
];

export default function StaffLayout() {
  const [desktopCollapsed, setDesktopCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [user, setUser] = useState(null);
  const location = useLocation();
  const navigate = useNavigate();
  const { add } = useToast();
  const { profile } = useProfile();

  useEffect(() => {
    let active = true;
    getCurrentUser()
      .then((u) => {
        if (active) setUser(u);
      })
      .catch((err) => {
        if (active && err?.status === 401) {
          logout();
          navigate("/login", { replace: true });
        }
      });
    return () => {
      active = false;
    };
  }, [navigate]);

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  const handleLogout = () => {
    logout();
    add({ title: "Signed out", message: "Staff session closed.", duration: 3500 });
    navigate("/", { replace: true });
  };

  const currentSection =
    STAFF_ROUTES.find((r) => location.pathname.startsWith(r.path))?.label ||
    "Staff console";

  return (
    <div className="flex min-h-screen bg-canvas">
      {/* Mobile backdrop */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 bg-ink/35 backdrop-blur-[2px] md:hidden"
          onClick={() => setMobileOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Sidebar */}
      <aside
        className={[
          "fixed inset-y-0 left-0 z-50 flex flex-col border-r border-border bg-surface transition-all duration-200 md:static",
          mobileOpen ? "translate-x-0 w-[248px]" : "-translate-x-full md:translate-x-0",
          desktopCollapsed ? "md:w-[76px]" : "md:w-[248px]",
        ].join(" ")}
      >
        <div className="flex h-16 items-center justify-between border-b border-border px-4">
          <NavLink
            to="/"
            className="inline-flex items-center overflow-hidden no-underline"
            end
          >
            <DentoraLogo
              size="small"
              showWordmark={!desktopCollapsed || mobileOpen}
            />
          </NavLink>
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="inline-flex h-9 w-9 items-center justify-center rounded-xl text-muted hover:bg-surface-soft hover:text-ink md:hidden"
            aria-label="Close sidebar"
          >
            <X size={18} />
          </button>
        </div>

        <nav className="flex flex-1 flex-col gap-1 p-3" aria-label="Staff navigation">
          <NavLink
            to="/admin/dashboard"
            title={desktopCollapsed ? "Admin dashboard" : undefined}
            className={({ isActive }) => [
              "flex min-h-[42px] items-center gap-3 rounded-xl px-3 py-2 text-sm font-medium transition-colors duration-150",
              desktopCollapsed && !mobileOpen ? "md:justify-center md:px-0" : "",
              isActive ? "bg-primary-soft text-primary font-semibold" : "text-muted hover:bg-surface-soft hover:text-ink",
            ].join(" ")}
          >
            <LayoutDashboard size={18} className="shrink-0" />
            <span className={desktopCollapsed && !mobileOpen ? "md:hidden" : ""}>Admin dashboard</span>
          </NavLink>
          {STAFF_ROUTES.map((r) => {
            const Icon = r.icon;
            return (
              <NavLink
                key={r.path}
                to={r.path}
                title={desktopCollapsed ? r.label : undefined}
                className={({ isActive }) =>
                  [
                    "flex min-h-[42px] items-center gap-3 rounded-xl px-3 py-2 text-sm font-medium transition-colors duration-150",
                    desktopCollapsed && !mobileOpen ? "md:justify-center md:px-0" : "",
                    isActive
                      ? "bg-primary-soft text-primary font-semibold"
                      : "text-muted hover:bg-surface-soft hover:text-ink",
                  ].join(" ")
                }
              >
                <Icon size={18} className="shrink-0" />
                <span className={desktopCollapsed && !mobileOpen ? "md:hidden" : ""}>
                  {r.label}
                </span>
              </NavLink>
            );
          })}

          <div className="my-2 border-t border-border" />

          <NavLink
            to="/call"
            title={desktopCollapsed ? "Patient Desk" : undefined}
            className={[
              "flex min-h-[42px] items-center gap-3 rounded-xl px-3 py-2 text-sm font-medium text-muted transition-colors hover:bg-surface-soft hover:text-ink",
              desktopCollapsed && !mobileOpen ? "md:justify-center md:px-0" : "",
            ].join(" ")}
          >
            <Phone size={18} className="shrink-0" />
            <span className={desktopCollapsed && !mobileOpen ? "md:hidden" : ""}>
              Patient Desk
            </span>
          </NavLink>
        </nav>

        <div className="border-t border-border p-3">
          <button
            type="button"
            onClick={handleLogout}
            title={desktopCollapsed ? "Sign out" : undefined}
            className={[
              "btn btn-secondary btn-block",
              desktopCollapsed && !mobileOpen ? "md:px-0" : "",
            ].join(" ")}
          >
            <LogOut size={16} className="shrink-0" />
            <span className={desktopCollapsed && !mobileOpen ? "md:hidden" : ""}>
              Sign out
            </span>
          </button>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-4 border-b border-border bg-surface/95 px-4 backdrop-blur-md sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="inline-flex h-9 w-9 items-center justify-center rounded-xl border border-border bg-surface text-ink hover:bg-surface-soft md:hidden"
              aria-label="Open navigation"
            >
              <Menu size={18} />
            </button>
            <button
              type="button"
              onClick={() => setDesktopCollapsed((c) => !c)}
              className="hidden h-9 w-9 items-center justify-center rounded-xl border border-border bg-surface text-muted transition-colors hover:bg-surface-soft hover:text-ink md:inline-flex"
              aria-label={desktopCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            >
              {desktopCollapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
            </button>
            <div>
              <span className="text-[0.6875rem] font-semibold uppercase tracking-wider text-muted">
                Staff Console
              </span>
              <h1 className="m-0 font-display text-base font-bold leading-tight text-ink sm:text-lg">
                {currentSection}
              </h1>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <NavLink to="/profile" className="inline-flex items-center gap-2 rounded-xl px-2 py-1.5 text-xs font-semibold text-ink hover:bg-surface-soft" aria-label="My profile">
              <ProfileAvatar profile={profile || user} />
              <span className="hidden md:inline">Profile</span>
            </NavLink>
            {user && (
              <div className="hidden items-center gap-2 sm:flex">
                <span className="text-xs font-medium text-muted">{user.email}</span>
                <StatusChip variant="idle" size="small">
                  {user.role}
                </StatusChip>
              </div>
            )}
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 lg:p-8">
          <div className="mx-auto max-w-[1200px]">
            {user?.role === "PATIENT" && (
              <div className="mb-6 rounded-2xl border border-warning/30 bg-warning-soft/75 px-4 py-3 text-xs text-warning">
                Signed in as a <strong>PATIENT</strong> account. Staff operations (such as registering dentists or admin tasks) require a <strong>DOCTOR</strong> or <strong>ADMIN</strong> account.
              </div>
            )}
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}

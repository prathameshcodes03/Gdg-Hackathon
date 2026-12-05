import React from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { dashboardForRole, isAuthenticated } from "./auth";
import { useProfile } from "./auth/ProfileContext";
import { ToastProvider } from "./components/ui/Toast";
import Landing from "./routes/Landing";
import Login from "./routes/Login";
import Register from "./routes/Register";
import Call from "./routes/Call";
import StaffLayout from "./routes/StaffLayout";
import Handoffs from "./routes/Handoffs";
import Calls from "./routes/Calls";
import CallDetail from "./routes/CallDetail";
import Analytics from "./routes/Analytics";
import Appointments from "./routes/Appointments";
import Profile from "./routes/Profile";
import DoctorLayout from "./routes/DoctorLayout";
import { DoctorAppointments, DoctorDashboard, DoctorSchedule } from "./routes/DoctorPortal";
import AdminLayout from "./routes/AdminLayout";
import { AdminDashboard, AdminDoctors } from "./routes/AdminPortal";
import { ProfileProvider } from "./auth/ProfileContext";
import Layout from "./components/layout/Layout";

function AuthChecking() {
  return <div className="flex min-h-[45vh] items-center justify-center px-5 text-sm text-muted" role="status">Checking your Dentora account…</div>;
}

function RequireRole({ allowed, children }) {
  const location = useLocation();
  const { user, authLoading, authError, refreshAuth } = useProfile();
  if (!isAuthenticated()) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (authLoading || !user && !authError) return <AuthChecking />;
  if (!user && authError) {
    return (
      <div className="mx-auto max-w-xl px-5 py-16 text-center">
        <p role="alert" className="text-sm text-danger">We couldn’t verify your session with Dentora.</p>
        <button type="button" onClick={() => refreshAuth().catch(() => null)} className="mt-3 font-semibold text-primary underline">Try again</button>
      </div>
    );
  }
  if (!allowed.includes(user.role)) return <Navigate to={dashboardForRole(user.role)} replace />;
  return children;
}

const ALL_ROLES = ["PATIENT", "DOCTOR", "ADMIN"];

export default function App() {
  return (
    <ToastProvider>
      <ProfileProvider>
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />

          <Route path="/profile" element={<RequireRole allowed={ALL_ROLES}><Layout /></RequireRole>}>
            <Route index element={<Profile />} />
          </Route>

          <Route path="/dashboard" element={<RequireRole allowed={["PATIENT"]}><Call /></RequireRole>} />
          <Route path="/call" element={<RequireRole allowed={["PATIENT", "ADMIN"]}><Call /></RequireRole>} />

          <Route path="/doctor" element={<RequireRole allowed={["DOCTOR"]}><DoctorLayout /></RequireRole>}>
            <Route index element={<Navigate to="/doctor/dashboard" replace />} />
            <Route path="dashboard" element={<DoctorDashboard />} />
            <Route path="appointments" element={<DoctorAppointments />} />
            <Route path="schedule" element={<DoctorSchedule />} />
            <Route path="profile" element={<Profile />} />
          </Route>

          <Route path="/admin" element={<RequireRole allowed={["ADMIN"]}><AdminLayout /></RequireRole>}>
            <Route index element={<Navigate to="/admin/dashboard" replace />} />
            <Route path="dashboard" element={<AdminDashboard />} />
            <Route path="doctors" element={<AdminDoctors />} />
          </Route>

          <Route path="/staff" element={<RequireRole allowed={["ADMIN"]}><StaffLayout /></RequireRole>}>
            <Route index element={<Navigate to="/staff/handoffs" replace />} />
            <Route path="handoffs" element={<Handoffs />} />
            <Route path="calls" element={<Calls />} />
            <Route path="calls/:id" element={<CallDetail />} />
            <Route path="analytics" element={<Analytics />} />
            <Route path="appointments" element={<Appointments />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </ProfileProvider>
    </ToastProvider>
  );
}

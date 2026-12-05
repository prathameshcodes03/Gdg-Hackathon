import React from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { isAuthenticated } from "./auth";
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

function RequireAuth({ children }) {
  const location = useLocation();
  if (!isAuthenticated()) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  return <>{children}</>;
}

export default function App() {
  return (
    <ToastProvider>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route
          path="/call"
          element={
            <RequireAuth>
              <Call />
            </RequireAuth>
          }
        />
        <Route
          path="/staff"
          element={
            <RequireAuth>
              <StaffLayout />
            </RequireAuth>
          }
        >
          <Route index element={<Navigate to="/staff/handoffs" replace />} />
          <Route path="handoffs" element={<Handoffs />} />
          <Route path="calls" element={<Calls />} />
          <Route path="calls/:id" element={<CallDetail />} />
          <Route path="analytics" element={<Analytics />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </ToastProvider>
  );
}

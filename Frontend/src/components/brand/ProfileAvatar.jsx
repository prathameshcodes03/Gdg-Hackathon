import React from "react";
import { UserRound } from "lucide-react";

export function profileInitials(profile) {
  const value = profile?.full_name?.trim() || profile?.email?.trim() || "";
  const parts = value.split(/[\s@._-]+/).filter(Boolean);
  return (parts.length > 1 ? `${parts[0][0]}${parts[1][0]}` : parts[0]?.slice(0, 2) || "").toUpperCase();
}

export default function ProfileAvatar({ profile, size = "sm", className = "" }) {
  const dimensions = size === "lg" ? "h-24 w-24 text-2xl" : "h-9 w-9 text-xs";
  return profile?.avatar_url ? (
    <img
      src={profile.avatar_url}
      alt={profile.full_name ? `${profile.full_name} profile picture` : "Profile picture"}
      className={`${dimensions} rounded-full border border-border object-cover ${className}`}
    />
  ) : (
    <span aria-label="Profile initials" className={`${dimensions} inline-flex shrink-0 items-center justify-center rounded-full bg-primary-soft font-bold text-primary ${className}`}>
      {profileInitials(profile) || <UserRound size={size === "lg" ? 36 : 16} aria-hidden="true" />}
    </span>
  );
}

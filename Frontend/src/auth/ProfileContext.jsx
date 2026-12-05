import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { getCurrentUser, getProfile, isAuthenticated, logout } from "../auth";

const ProfileContext = createContext({
  user: null,
  profile: null,
  authLoading: false,
  profileLoading: false,
  authError: null,
  refreshAuth: async () => null,
  refreshProfile: async () => null,
});

export function ProfileProvider({ children }) {
  const [user, setUser] = useState(null);
  const [profile, setProfile] = useState(null);
  const [authLoading, setAuthLoading] = useState(false);
  const [profileLoading, setProfileLoading] = useState(false);
  const [authError, setAuthError] = useState(null);
  const requestVersion = useRef(0);
  const location = useLocation();

  const refreshProfile = useCallback(async () => {
    if (!isAuthenticated()) {
      setProfile(null);
      return null;
    }
    const result = await getProfile();
    setProfile(result);
    setUser((current) => current ? { ...current, ...result } : current);
    return result;
  }, []);

  const refreshAuth = useCallback(async () => {
    if (!isAuthenticated()) {
      requestVersion.current += 1;
      setUser(null);
      setProfile(null);
      setAuthError(null);
      setAuthLoading(false);
      setProfileLoading(false);
      return null;
    }

    const version = ++requestVersion.current;
    setAuthLoading(true);
    setProfileLoading(true);
    setAuthError(null);
    try {
      const currentUser = await getCurrentUser();
      if (version !== requestVersion.current) return null;
      setUser(currentUser);
      try {
        const currentProfile = await getProfile();
        if (version === requestVersion.current) {
          setProfile(currentProfile);
          setUser({ ...currentUser, ...currentProfile });
        }
      } catch (profileError) {
        if (profileError?.status === 401) throw profileError;
        if (version === requestVersion.current) setProfile(currentUser);
      }
      return currentUser;
    } catch (error) {
      if (version === requestVersion.current) {
        if (error?.status === 401) {
          logout();
          setUser(null);
          setProfile(null);
        } else {
          setAuthError(error);
        }
      }
      throw error;
    } finally {
      if (version === requestVersion.current) {
        setAuthLoading(false);
        setProfileLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    refreshAuth().catch(() => null);
  }, [location.pathname, refreshAuth]);

  return (
    <ProfileContext.Provider value={{
      user,
      profile,
      authLoading,
      profileLoading,
      authError,
      refreshAuth,
      refreshProfile,
      setUser,
      setProfile,
    }}>
      {children}
    </ProfileContext.Provider>
  );
}

export function useProfile() {
  return useContext(ProfileContext);
}

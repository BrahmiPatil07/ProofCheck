import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { apiRequest, setStoredToken } from "../api/client";
import { supabase } from "../lib/supabaseClient";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const activeAuthFlowRef = useRef(false);

  const syncCurrentUser = useCallback(async (session) => {
    const accessToken = session?.access_token;
    if (!accessToken) {
      setStoredToken(null);
      setUser(null);
      return null;
    }

    setStoredToken(accessToken);
    try {
      const me = await apiRequest("/api/auth/me");
      setUser(me);
      return me;
    } catch (err) {
      if (err?.status === 401) {
        await supabase.auth.signOut();
        setStoredToken(null);
        setUser(null);
      }
      return null;
    }
  }, []);

  useEffect(() => {
    let mounted = true;

    supabase.auth
      .getSession()
      .then(async ({ data }) => {
        if (!mounted) return;
        await syncCurrentUser(data?.session || null);
      })
      .catch(() => {
        if (!mounted) return;
        setStoredToken(null);
        setUser(null);
      })
      .finally(() => {
        if (mounted) {
          setLoading(false);
        }
      });

    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((event, session) => {
      if (!mounted) return;
      if (event === "SIGNED_OUT" || !session?.access_token) {
        setStoredToken(null);
        setUser(null);
        return;
      }

      setStoredToken(session.access_token);
      if (event === "SIGNED_IN" && !activeAuthFlowRef.current) {
        setTimeout(() => {
          if (mounted) {
            syncCurrentUser(session);
          }
        }, 0);
      }
    });

    return () => {
      mounted = false;
      subscription.unsubscribe();
    };
  }, [syncCurrentUser]);

  const login = useCallback(async (email, password) => {
    activeAuthFlowRef.current = true;
    try {
      const { data, error } = await supabase.auth.signInWithPassword({
        email,
        password,
      });
      if (error) {
        throw new Error(error.message || "Sign in failed. Check your credentials and try again.");
      }
      const token = data.session?.access_token;
      if (!token) {
        throw new Error("No active session returned by authentication service.");
      }
      setStoredToken(token);
      const me = await apiRequest("/api/auth/me");
      setUser(me);
      return me;
    } finally {
      activeAuthFlowRef.current = false;
    }
  }, []);

  const register = useCallback(async (fullName, email, password) => {
    activeAuthFlowRef.current = true;
    try {
      const { data, error } = await supabase.auth.signUp({
        email,
        password,
        options: {
          data: {
            full_name: fullName,
          },
        },
      });
      if (error) {
        throw new Error(error.message || "Registration failed. Please check your details.");
      }
      if (data.user && Array.isArray(data.user.identities) && data.user.identities.length === 0) {
        throw new Error("An account with this email address already exists.");
      }

      const token = data.session?.access_token;
      if (token) {
        setStoredToken(token);
        const me = await apiRequest("/api/auth/me");
        setUser(me);
        return { user: me, requiresEmailConfirmation: false };
      }

      setStoredToken(null);
      setUser(null);
      return { user: null, requiresEmailConfirmation: true };
    } finally {
      activeAuthFlowRef.current = false;
    }
  }, []);

  const logout = useCallback(async () => {
    await supabase.auth.signOut();
    setStoredToken(null);
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, loading, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}

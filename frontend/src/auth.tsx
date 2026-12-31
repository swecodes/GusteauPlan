import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api, ApiError, post, type Me } from "./api";

interface Auth {
  me: Me | null;
  member: boolean; // signed in with Google (a trial guest is not)
  trialsLeft: number | null; // free runs this browser has left, null while loading
  loading: boolean;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<Auth | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [trialsLeft, setTrialsLeft] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    const [who, trial] = await Promise.allSettled([api<Me>("/me"), api<{ trials_left: number }>("/trial")]);
    if (who.status === "rejected" && !(who.reason instanceof ApiError && who.reason.status === 401)) console.error(who.reason);
    setMe(who.status === "fulfilled" ? who.value : null);
    setTrialsLeft(trial.status === "fulfilled" ? trial.value.trials_left : 0);
    setLoading(false);
  }, []);

  const signOut = useCallback(async () => {
    await post("/auth/logout");
    await refresh();
  }, [refresh]);

  const member = !!me && !me.guest;

  useEffect(() => {
    refresh();
  }, [refresh]);

  return <AuthContext.Provider value={{ me, member, trialsLeft, loading, refresh, signOut }}>{children}</AuthContext.Provider>;
}

export function useAuth(): Auth {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error("useAuth must be used inside AuthProvider");
  return auth;
}

// Google Identity Services, loaded by the script tag in index.html.
interface GoogleId {
  initialize(options: { client_id: string; callback: (r: { credential: string }) => void }): void;
  renderButton(el: HTMLElement, options: Record<string, string | number>): void;
}
declare global {
  interface Window {
    google?: { accounts: { id: GoogleId } };
  }
}

/** Google's own sign-in button. The credential goes to our backend once; we keep only our session cookie. */
export function SignInButton() {
  const { refresh } = useAuth();
  const slot = useRef<HTMLDivElement>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID as string | undefined;
    if (!clientId) {
      setError("Sign-in isn't set up: VITE_GOOGLE_CLIENT_ID is missing.");
      return;
    }
    let tries = 0;
    const timer = window.setInterval(() => {
      const google = window.google;
      if (!google || !slot.current) {
        if (++tries > 50) {
          window.clearInterval(timer);
          setError("Google sign-in didn't load. Check your connection and reload.");
        }
        return;
      }
      window.clearInterval(timer);
      google.accounts.id.initialize({
        client_id: clientId,
        callback: async ({ credential }) => {
          try {
            await post("/auth/google", { credential });
            await refresh();
          } catch (e) {
            setError(e instanceof Error ? e.message : "Sign-in failed.");
          }
        },
      });
      google.accounts.id.renderButton(slot.current, { theme: "outline", size: "large", text: "signin_with", shape: "rectangular" });
    }, 100);
    return () => window.clearInterval(timer);
  }, [refresh]);

  return (
    <div>
      <div ref={slot} />
      {error && <p className="error-text">{error}</p>}
    </div>
  );
}

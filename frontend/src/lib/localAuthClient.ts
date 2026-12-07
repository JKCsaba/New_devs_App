// Local authentication client to replace Supabase
interface AuthUser {
  id: string;
  email: string;
  name?: string;
  is_admin?: boolean;
  tenant_id?: string;
  app_metadata?: any;
  user_metadata?: any;
  created_at?: string;
}

interface AuthSession {
  access_token: string;
  refresh_token?: string;
  user: AuthUser;
  token_type: string;
  expires_in?: number;
}

interface AuthResponse {
  data: { user: AuthUser | null; session: AuthSession | null };
  user: AuthUser | null;
  session: AuthSession | null;
  error: Error | null;
}

interface SignInCredentials {
  email: string;
  password: string;
}

class LocalAuthClient {
  private subscribers: ((event: string, session: AuthSession | null) => void)[] = [];
  private session: AuthSession | null = null;
  private storageKey = 'base360-auth-token';

  constructor() {
    this.loadSession();
    if (typeof window !== 'undefined') {
      window.addEventListener('storage', (event) => {
        if (event.storageArea !== localStorage || (event.key !== this.storageKey && event.key !== null)) return;
        // Read the latest value: an older queued event may describe a superseded login.
        this.loadSession();
        // Notify without writing back to storage and creating another tab event.
        this.notifySubscribers(this.session ? 'SIGNED_IN' : 'SIGNED_OUT', this.session);
      });
    }
  }

  private getApiUrl(): string {
    return import.meta.env.VITE_API_URL || import.meta.env.VITE_BACKEND_URL || 'http://localhost:8000';
  }

  private notifySubscribers(event: string, session: AuthSession | null) {
    console.log(`📣 [LocalAuth] Notifying ${this.subscribers.length} subscribers of event: ${event}`);
    this.subscribers.forEach((callback) => {
      try {
        callback(event, session);
      } catch (e) {
        console.error('📣 [LocalAuth] Error in subscriber callback:', e);
      }
    });
  }

  private saveSession(session: AuthSession | null) {
    this.session = session;
    if (session) {
      localStorage.setItem(this.storageKey, JSON.stringify(session));
      this.notifySubscribers('SIGNED_IN', session);
    } else {
      localStorage.removeItem(this.storageKey);
      this.notifySubscribers('SIGNED_OUT', null);
    }
  }

  private loadSession() {
    this.session = null;
    try {
      const stored = localStorage.getItem(this.storageKey);
      if (stored) {
        const session = JSON.parse(stored);
        if (typeof session?.access_token === 'string' && session.access_token.length > 0
          && typeof session?.user?.id === 'string' && session.user.id.length > 0
          && typeof session?.user?.email === 'string' && session.user.email.length > 0) {
          this.session = session;
        }
      }
    } catch (error) {
      console.warn('[LocalAuth] Failed to load session from storage:', error);
    }
  }

  async signInWithPassword(credentials: SignInCredentials): Promise<AuthResponse> {
    try {
      const response = await fetch(`${this.getApiUrl()}/api/v1/auth/login`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(credentials),
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || data.error || `HTTP ${response.status}`);
      }

      if (data.error) {
        throw new Error(data.error);
      }

      const session: AuthSession = {
        access_token: data.access_token,
        token_type: data.token_type || 'bearer',
        user: data.user,
      };

      this.saveSession(session);

      return {
        data: { user: data.user, session },
        user: data.user,
        session: session,
        error: null,
      };
    } catch (error: any) {
      console.error('[LocalAuth] Sign in failed:', error);
      return {
        data: { user: null, session: null },
        user: null,
        session: null,
        error: error,
      };
    }
  }

  async signOut(): Promise<{ error: Error | null }> {
    const signingOutSession = this.session;
    try {
      // Call backend logout endpoint if needed
      if (signingOutSession?.access_token) {
        try {
          await fetch(`${this.getApiUrl()}/api/v1/auth/logout`, {
            method: 'POST',
            headers: {
              'Authorization': `Bearer ${signingOutSession.access_token}`,
            },
          });
        } catch (logoutError) {
          console.warn('[LocalAuth] Backend logout failed (continuing):', logoutError);
        }
      }

      // Another tab may have signed in while the logout request was pending.
      if (this.session === signingOutSession) this.saveSession(null);

      return { error: null };
    } catch (error: any) {
      console.error('[LocalAuth] Sign out failed:', error);
      return { error: error };
    }
  }

  async getSession(): Promise<{ data: { session: AuthSession | null } }> {
    // Check if current session is still valid
    const checkedSession = this.session;
    if (checkedSession?.access_token) {
      try {
        // Verify token is still valid by calling a protected endpoint
        const response = await fetch(`${this.getApiUrl()}/api/v1/auth/me`, {
          headers: {
            'Authorization': `Bearer ${checkedSession.access_token}`,
          },
        });

        // An older validation must not clear a newly signed-in account.
        if (this.session !== checkedSession) {
          return { data: { session: this.session } };
        }
        if (response.ok) {
          return { data: { session: this.session } };
        } else if (response.status === 401 || response.status === 403) {
          // Session invalid, clear it
          this.saveSession(null);
        }
      } catch (error) {
        console.warn('[LocalAuth] Session validation failed:', error);
        // A temporary network error does not invalidate the local identity.
        return { data: { session: this.session } };
      }
      return { data: { session: this.session } };
    }

    return { data: { session: null } };
  }

  async getUser(token?: string): Promise<{ data: { user: AuthUser | null }; user: AuthUser | null }> {
    const tokenToUse = token || this.session?.access_token;

    if (!tokenToUse) {
      return { data: { user: null }, user: null };
    }

    try {
      const response = await fetch(`${this.getApiUrl()}/api/v1/auth/me`, {
        headers: {
          'Authorization': `Bearer ${tokenToUse}`,
        },
      });

      if (response.ok) {
        const userData = await response.json();
        return { data: { user: userData }, user: userData };
      } else {
        return { data: { user: null }, user: null };
      }
    } catch (error) {
      console.error('[LocalAuth] Get user failed:', error);
      return { data: { user: null }, user: null };
    }
  }

  async setSession(session: AuthSession): Promise<{ error: Error | null }> {
    try {
      this.saveSession(session);
      return { error: null };
    } catch (error: any) {
      return { error: error };
    }
  }

  // Mock auth state change handler for compatibility
  onAuthStateChange(callback: (event: string, session: AuthSession | null) => void) {
    // Register subscriber
    this.subscribers.push(callback);

    // Call immediately with current state
    callback('INITIAL_SESSION', this.session);

    // Return unsubscribe function
    return {
      data: {
        subscription: {
          unsubscribe: () => {
            this.subscribers = this.subscribers.filter(cb => cb !== callback);
          }
        }
      }
    };
  }

  // Mock admin interface for compatibility
  get auth() {
    return {
      admin: {
        getUser: this.getUser.bind(this),
        getUserById: (id: string) => this.getUser(),
        listUsers: () => Promise.resolve([]), // Mock implementation
      },
      signInWithPassword: this.signInWithPassword.bind(this),
      signOut: this.signOut.bind(this),
      getSession: this.getSession.bind(this),
      getUser: this.getUser.bind(this),
      setSession: this.setSession.bind(this),
      onAuthStateChange: this.onAuthStateChange.bind(this),
    };
  }
}


export const localAuthClient = new LocalAuthClient();
export default localAuthClient;

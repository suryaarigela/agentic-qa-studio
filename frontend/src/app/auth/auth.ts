import { HttpClient, HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { firstValueFrom, tap } from 'rxjs';

/** Dashboard sign-in state. The session itself is an HttpOnly cookie the browser sends to /api. */
@Injectable({ providedIn: 'root' })
export class Auth {
  private http = inject(HttpClient);
  /** The backend has a password configured. */
  readonly required = signal(false);
  /** Show the sign-in screen (no or expired session). */
  readonly needsLogin = signal(false);

  async init(): Promise<void> {
    try {
      const s = await firstValueFrom(this.http.get<{ required: boolean; authenticated: boolean }>('/api/auth/status'));
      this.required.set(s.required);
      this.needsLogin.set(s.required && !s.authenticated);
    } catch {
      /* backend down: the dashboard shows its own connection errors */
    }
  }

  login(password: string) {
    return this.http.post('/api/auth/login', { password });
  }

  async logout(): Promise<void> {
    await firstValueFrom(this.http.post('/api/auth/logout', {}));
    location.reload();
  }
}

/** Any 401 from the API (session missing or expired) brings back the sign-in screen. */
export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const auth = inject(Auth);
  return next(req).pipe(
    tap({
      error: (e: unknown) => {
        if (e instanceof HttpErrorResponse && e.status === 401 && !req.url.startsWith('/api/auth/')) {
          auth.needsLogin.set(true);
        }
      },
    }),
  );
};

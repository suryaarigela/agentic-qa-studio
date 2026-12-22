import { HttpErrorResponse } from '@angular/common/http';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { Auth } from './auth';

/** Full-screen sign-in shown when the backend requires a password and there is no valid session. */
@Component({
  selector: 'app-login-gate',
  imports: [FormsModule, MatButtonModule, MatFormFieldModule, MatIconModule, MatInputModule],
  template: `
    <div class="gate">
      <form class="card" (ngSubmit)="submit()">
        <div class="logo"><mat-icon>hub</mat-icon></div>
        <h1>Agentic QA Studio</h1>
        <p>Sign in to run and review tests.</p>
        <mat-form-field appearance="outline">
          <mat-label>Password</mat-label>
          <input matInput type="password" name="password" autocomplete="current-password"
                 [(ngModel)]="password" required autofocus />
        </mat-form-field>
        @if (error()) { <div class="err">{{ error() }}</div> }
        <button mat-flat-button type="submit" [disabled]="!password || busy()">Sign in</button>
      </form>
    </div>
  `,
  styles: `
    .gate { position: fixed; inset: 0; z-index: 3000; display: grid; place-items: center;
            background: radial-gradient(ellipse at top, #1b1f4a 0%, var(--bg) 60%); }
    .card { width: min(360px, 92vw); display: flex; flex-direction: column; gap: 10px; padding: 28px;
            background: var(--panel); border: 1px solid var(--line-strong); border-radius: 16px; }
    .logo { width: 44px; height: 44px; border-radius: 12px; display: grid; place-items: center; background: var(--grad); }
    .logo mat-icon { color: #fff; }
    h1 { margin: 6px 0 0; font-size: 20px; color: var(--text); }
    p { margin: 0 0 8px; color: var(--muted); font-size: 13px; }
    .err { color: #fca5a5; font-size: 13px; margin-top: -6px; }
  `,
})
export class LoginGate {
  private auth = inject(Auth);
  password = '';
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);

  submit(): void {
    this.busy.set(true);
    this.error.set(null);
    this.auth.login(this.password).subscribe({
      next: () => location.reload(), // reload so every panel and the live stream start with the session
      error: (e: HttpErrorResponse) => {
        this.busy.set(false);
        this.error.set(e.status === 429 ? 'Too many attempts. Wait a minute and try again.' : 'Wrong password.');
      },
    });
  }
}

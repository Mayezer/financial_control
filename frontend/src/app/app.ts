import { HttpClient } from '@angular/common/http';
import { Component, inject, signal } from '@angular/core';
import { timeout } from 'rxjs';

@Component({
  selector: 'app-root',
  templateUrl: './app.html',
})
export class App {
  private readonly http = inject(HttpClient);
  readonly connection = signal<'checking' | 'ready' | 'unavailable'>('checking');

  constructor() {
    this.checkConnection();
  }

  checkConnection(): void {
    this.connection.set('checking');
    this.http.get<{ status: string }>('/api/actuator/health/readiness')
      .pipe(timeout(10000))
      .subscribe({
        next: (health) => this.connection.set(health.status === 'UP' ? 'ready' : 'unavailable'),
        error: () => this.connection.set('unavailable'),
      });
  }
}


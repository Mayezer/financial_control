import { HttpClient } from '@angular/common/http';
import { Component, HostListener, inject, signal } from '@angular/core';
import { timeout } from 'rxjs';
import { Categories } from './categories/categories';

@Component({
  selector: 'app-root',
  templateUrl: './app.html',
  imports: [Categories],
})
export class App {
  private readonly http = inject(HttpClient);
  readonly connection = signal<'checking' | 'ready' | 'unavailable'>('checking');
  readonly page = signal(location.hash === '#categories' ? 'categories' : 'overview');

  @HostListener('window:hashchange')
  onHashChange(): void {
    if (location.hash === '#categories') this.page.set('categories');
    else if (location.hash === '#overview' || location.hash === '') this.page.set('overview');
  }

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


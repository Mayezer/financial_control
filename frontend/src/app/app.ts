import { HttpClient } from '@angular/common/http';
import { Component, HostListener, inject, signal } from '@angular/core';
import { timeout } from 'rxjs';
import { Categories } from './categories/categories';
import { Transactions } from './transactions/transactions';
import { TransactionList } from './transactions/transaction-list';
import { MonthlyReportComponent } from './reports/monthly-report';
import { Receipts } from './receipts/receipts';

@Component({
  selector: 'app-root',
  templateUrl: './app.html',
  imports: [Categories, Transactions, TransactionList, MonthlyReportComponent, Receipts],
})
export class App {
  private readonly http = inject(HttpClient);
  readonly connection = signal<'checking' | 'ready' | 'unavailable'>('checking');
  readonly page = signal(this.pageFromHash());
  readonly compact = signal(window.innerWidth < 900);
  readonly menuOpen = signal(!this.compact());
  readonly dark = signal(this.initialTheme());

  private initialTheme(): boolean {
    try {
      const saved = localStorage.getItem('financial-control-theme');
      if (saved === 'dark' || saved === 'light') return saved === 'dark';
    } catch { /* The theme remains usable when storage is unavailable. */ }
    return window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false;
  }

  toggleTheme(): void {
    this.dark.update((dark) => !dark);
    this.applyTheme();
    try { localStorage.setItem('financial-control-theme', this.dark() ? 'dark' : 'light'); } catch { /* Keep the in-memory choice. */ }
  }

  private applyTheme(): void {
    document.documentElement.dataset['theme'] = this.dark() ? 'dark' : 'light';
  }

  closeMenu(): void {
    this.menuOpen.set(false);
    document.getElementById('menu-toggle')?.focus();
  }

  navigate(): void {
    if (this.compact()) this.closeMenu();
  }

  @HostListener('window:resize')
  resize(): void {
    const compact = window.innerWidth < 900;
    if (compact !== this.compact()) {
      this.compact.set(compact);
      this.menuOpen.set(!compact);
    }
  }

  @HostListener('document:keydown', ['$event'])
  menuKeyboard(event: KeyboardEvent): void {
    if (!this.menuOpen() || !this.compact()) return;
    if (event.key === 'Escape') this.closeMenu();
    if (event.key !== 'Tab') return;
    const controls = [...document.querySelectorAll<HTMLElement>('#navigation button, #navigation a')];
    const first = controls[0], last = controls.at(-1);
    if (!first || !last) return;
    if (!controls.includes(document.activeElement as HTMLElement) || (event.shiftKey && document.activeElement === first)) {
      event.preventDefault(); (event.shiftKey ? last : first).focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault(); first.focus();
    }
  }

  private pageFromHash(): string {
    return ['#categories', '#transactions', '#reports', '#receipts'].includes(location.hash) ? location.hash.slice(1) : 'overview';
  }

  @HostListener('window:hashchange')
  onHashChange(): void {
    if (['#categories', '#transactions', '#reports', '#receipts'].includes(location.hash)) this.page.set(this.pageFromHash());
    else if (location.hash === '#overview' || location.hash === '') this.page.set('overview');
  }

  constructor() {
    this.applyTheme();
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


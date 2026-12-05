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

  private pageFromHash(): string {
    return ['#categories', '#transactions', '#reports', '#receipts'].includes(location.hash) ? location.hash.slice(1) : 'overview';
  }

  @HostListener('window:hashchange')
  onHashChange(): void {
    if (['#categories', '#transactions', '#reports', '#receipts'].includes(location.hash)) this.page.set(this.pageFromHash());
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


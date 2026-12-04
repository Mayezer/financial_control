import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { forkJoin, Subscription } from 'rxjs';
import { Category, CategoryService } from '../categories/category.service';
import { ListedTransaction, TransactionFilters, TransactionService } from './transaction.service';
import { formatAmount } from './transaction-values';

const EMPTY_FILTERS: TransactionFilters = { month: '', year: '', type: '', categoryId: '' };

@Component({
  selector: 'app-transaction-list',
  templateUrl: './transaction-list.html',
})
export class TransactionList {
  private readonly service = inject(TransactionService);
  private readonly categoryService = inject(CategoryService);
  private readonly destroyRef = inject(DestroyRef);
  private request?: Subscription;
  private appliedFilters = { ...EMPTY_FILTERS };
  readonly filters = signal({ ...EMPTY_FILTERS });
  readonly categories = signal<Category[]>([]);
  readonly transactions = signal<ListedTransaction[]>([]);
  readonly loading = signal(false);
  readonly loadError = signal(false);
  readonly yearError = signal('');
  readonly formatAmount = formatAmount;
  readonly months = ['Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
    'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro'];

  constructor() {
    this.load();
  }

  change(field: keyof TransactionFilters, value: string): void {
    this.filters.update((filters) => ({ ...filters, [field]: value }));
    if (field === 'year') this.yearError.set('');
  }

  apply(event: Event): void {
    event.preventDefault();
    const year = this.filters().year;
    if (year && (!/^[0-9]{1,4}$/.test(year) || Number(year) < 1)) {
      this.yearError.set('Informe um ano de 1 a 9999 ou deixe em branco.');
      return;
    }
    this.appliedFilters = { ...this.filters() };
    this.load();
  }

  clear(): void {
    this.filters.set({ ...EMPTY_FILTERS });
    this.appliedFilters = { ...EMPTY_FILTERS };
    this.yearError.set('');
    this.load();
  }

  load(): void {
    this.request?.unsubscribe();
    this.loading.set(true);
    this.loadError.set(false);
    this.transactions.set([]);
    this.request = forkJoin({
      categories: this.categoryService.list(), transactions: this.service.list(this.appliedFilters),
    }).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: ({ categories, transactions }) => {
        this.categories.set(categories);
        this.transactions.set(transactions);
        this.loading.set(false);
      },
      error: () => {
        this.loading.set(false);
        this.loadError.set(true);
      },
    });
  }

  formatDate(value: string): string {
    return value.split('-').reverse().join('/');
  }
}

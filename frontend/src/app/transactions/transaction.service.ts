import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

export interface CalendarContext {
  today: string;
  timeZone: string;
}

export interface TransactionInput {
  type: string;
  amount: string;
  categoryId: number;
  movementDate: string;
  description: string;
}

export interface Transaction extends TransactionInput {
  id: number;
}

export interface ListedTransaction extends Transaction {
  categoryName: string;
}

export interface TransactionFilters {
  month: string;
  year: string;
  type: string;
  categoryId: string;
}

@Injectable({ providedIn: 'root' })
export class TransactionService {
  private readonly http = inject(HttpClient);

  context() {
    return this.http.get<CalendarContext>('/api/transactions/context');
  }

  list(filters: TransactionFilters) {
    const params = Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== ''));
    return this.http.get<ListedTransaction[]>('/api/transactions', { params });
  }

  update(id: number, input: TransactionInput) {
    return this.http.put<Transaction>(`/api/transactions/${id}`, input);
  }

  delete(id: number) {
    return this.http.delete<void>(`/api/transactions/${id}`);
  }

  create(input: TransactionInput, requestKey: string) {
    return this.http.post<Transaction>('/api/transactions', input, { headers: { 'Idempotency-Key': requestKey } });
  }
}

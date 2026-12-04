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

@Injectable({ providedIn: 'root' })
export class TransactionService {
  private readonly http = inject(HttpClient);

  context() {
    return this.http.get<CalendarContext>('/api/transactions/context');
  }

  create(input: TransactionInput) {
    return this.http.post<Transaction>('/api/transactions', input);
  }
}

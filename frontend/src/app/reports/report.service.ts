import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

export interface ReportPeriod {
  month: string;
  year: string;
}

export interface CategoryReport {
  categoryId: number;
  categoryName: string;
  income: string;
  expenses: string;
  transactionCount: number;
}

export interface MonthlyReport {
  month: number;
  year: number;
  income: string;
  expenses: string;
  balance: string;
  transactionCount: number;
  categories: CategoryReport[];
}

@Injectable({ providedIn: 'root' })
export class ReportService {
  private readonly http = inject(HttpClient);

  monthly(period: ReportPeriod) {
    return this.http.get<MonthlyReport>('/api/reports/monthly', { params: { ...period } });
  }

  pdf(period: ReportPeriod) {
    return this.http.get('/api/reports/monthly/pdf', { params: { ...period }, responseType: 'blob' });
  }
}

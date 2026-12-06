import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Subscription, timeout } from 'rxjs';
import { TransactionService } from '../transactions/transaction.service';
import { formatAmount } from '../transactions/transaction-values';
import { MonthlyReport, ReportPeriod, ReportService } from './report.service';

@Component({
  selector: 'app-monthly-report',
  templateUrl: './monthly-report.html',
})
export class MonthlyReportComponent {
  private readonly service = inject(ReportService);
  private readonly calendar = inject(TransactionService);
  private readonly destroyRef = inject(DestroyRef);
  private request?: Subscription;
  private appliedPeriod: ReportPeriod | null = null;
  readonly filters = signal<ReportPeriod>({ month: '', year: '' });
  readonly errors = signal<Partial<ReportPeriod>>({});
  readonly report = signal<MonthlyReport | null>(null);
  readonly loading = signal(false);
  readonly loadError = signal(false);
  readonly downloading = signal(false);
  readonly downloadError = signal('');
  readonly formatAmount = formatAmount;
  readonly months = ['Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
    'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro'];

  constructor() {
    this.load();
  }

  change(field: keyof ReportPeriod, value: string): void {
    this.filters.update((filters) => ({ ...filters, [field]: value }));
    this.errors.update((errors) => ({ ...errors, [field]: '' }));
  }

  apply(event: Event): void {
    event.preventDefault();
    const { month, year } = this.filters();
    const errors: Partial<ReportPeriod> = {};
    if (!/^[0-9]{1,2}$/.test(month) || Number(month) < 1 || Number(month) > 12) {
      errors.month = 'Selecione um mês de 1 a 12.';
    }
    if (!/^[0-9]{1,4}$/.test(year) || Number(year) < 1) errors.year = 'Informe um ano de 1 a 9999.';
    this.errors.set(errors);
    if (Object.keys(errors).length) return;
    this.appliedPeriod = { month, year };
    this.load();
  }

  load(): void {
    this.request?.unsubscribe();
    this.loading.set(true);
    this.loadError.set(false);
    this.report.set(null);
    this.downloadError.set('');
    if (!this.appliedPeriod) {
      this.request = this.calendar.context().pipe(timeout(15000), takeUntilDestroyed(this.destroyRef)).subscribe({
        next: ({ today }) => {
          this.appliedPeriod = { month: String(Number(today.slice(5, 7))), year: today.slice(0, 4) };
          this.filters.set({ ...this.appliedPeriod });
          this.load();
        },
        error: () => this.failed(),
      });
      return;
    }
    this.request = this.service.monthly(this.appliedPeriod)
      .pipe(timeout(15000), takeUntilDestroyed(this.destroyRef)).subscribe({
        next: (report) => {
          this.report.set(report);
          this.loading.set(false);
        },
        error: () => this.failed(),
      });
  }

  downloadPdf(): void {
    const report = this.report();
    if (!report || this.loading() || this.downloading()) return;
    const period = { month: String(report.month), year: String(report.year) };
    this.downloading.set(true);
    this.downloadError.set('');
    this.service.pdf(period).pipe(timeout(30000), takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (blob) => {
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `relatorio-mensal-${period.year}-${period.month.padStart(2, '0')}.pdf`;
        link.click();
        URL.revokeObjectURL(url);
        this.downloading.set(false);
      },
      error: () => {
        this.downloading.set(false);
        this.downloadError.set('Não foi possível baixar o PDF. Confira os serviços locais e tente novamente.');
      },
    });
  }

  private failed(): void {
    this.loading.set(false);
    this.loadError.set(true);
  }
}

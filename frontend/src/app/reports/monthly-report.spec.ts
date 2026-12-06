import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MonthlyReportComponent } from './monthly-report';
import { MonthlyReport } from './report.service';

describe('MonthlyReportComponent', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<MonthlyReportComponent>;
  const summary: MonthlyReport = {
    month: 11, year: 2025, income: '1000.00', expenses: '80.00', balance: '920.00', transactionCount: 2,
    categories: [
      { categoryId: 7, categoryName: 'Mercado', income: '0.00', expenses: '80.00', transactionCount: 1 },
      { categoryId: 8, categoryName: 'Salário', income: '1000.00', expenses: '0.00', transactionCount: 1 },
    ],
  };

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [MonthlyReportComponent], providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(MonthlyReportComponent);
    fixture.detectChanges();
  });

  afterEach(() => { http.verify(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

  it('downloads the displayed period rather than unapplied filters and prevents repeated clicks', () => {
    initialize(); change('month', '12'); change('year', '2026');
    const create = vi.fn().mockReturnValue('blob:monthly-report');
    const revoke = vi.fn();
    vi.stubGlobal('URL', { createObjectURL: create, revokeObjectURL: revoke });
    let filename = '';
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { filename = this.download; });
    const button = fixture.nativeElement.querySelector('.report-actions .primary-button');
    button.click(); fixture.detectChanges();
    expect(button.disabled).toBe(true);
    fixture.componentInstance.downloadPdf();
    const request = http.expectOne('/api/reports/monthly/pdf?month=11&year=2025');
    expect(request.request.responseType).toBe('blob');
    request.flush(new Blob(['%PDF-1.7'], { type: 'application/pdf' })); fixture.detectChanges();
    expect(click).toHaveBeenCalledOnce();
    expect(filename).toBe('relatorio-mensal-2025-11.pdf');
    expect(create).toHaveBeenCalledOnce(); expect(revoke).toHaveBeenCalledWith('blob:monthly-report');
    expect(button.disabled).toBe(false);
  });

  it('preserves the report after a PDF failure and lets the user retry', () => {
    initialize(); fixture.componentInstance.downloadPdf();
    http.expectOne('/api/reports/monthly/pdf?month=11&year=2025').flush(new Blob(), { status: 503, statusText: 'Unavailable' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Não foi possível baixar o PDF');
    expect(fixture.nativeElement.textContent).toContain('R$ 920,00');
    fixture.componentInstance.downloadPdf();
    const retry = http.expectOne('/api/reports/monthly/pdf?month=11&year=2025');
    fixture.destroy(); expect(retry.cancelled).toBe(true);
  });

  function finish(report = summary, month = '11', year = '2025'): void {
    const request = http.expectOne(`/api/reports/monthly?month=${month}&year=${year}`);
    expect(request.request.method).toBe('GET');
    request.flush(report);
    fixture.detectChanges();
  }

  function initialize(report = summary): void {
    http.expectOne('/api/transactions/context').flush({ today: '2025-11-30', timeZone: 'America/Sao_Paulo' });
    finish(report);
  }

  function change(field: string, value: string): void {
    const input = fixture.nativeElement.querySelector(`#report-${field}`);
    input.value = value;
    input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input'));
    fixture.detectChanges();
  }

  function apply(): void {
    fixture.nativeElement.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    fixture.detectChanges();
  }

  it('uses the backend calendar for the initial month and shows the three exact totals', () => {
    expect(fixture.nativeElement.textContent).toContain('Carregando relatório');
    expect(fixture.nativeElement.querySelector('dl')).toBeNull();
    initialize();
    expect(fixture.nativeElement.querySelector('#report-month').value).toBe('11');
    expect(fixture.nativeElement.querySelector('#report-year').value).toBe('2025');
    const text = fixture.nativeElement.textContent;
    expect(text).toContain('Novembro de 2025');
    for (const amount of ['R$ 1.000,00', 'R$ 80,00', 'R$ 920,00']) expect(text).toContain(amount);
    expect(text).not.toContain('Nenhum lançamento neste período');
  });

  it('applies month and year together and labels the result with its applied period', () => {
    initialize(); change('month', '12'); change('year', '2024'); apply();
    expect(fixture.nativeElement.querySelector('dl')).toBeNull();
    finish({ ...summary, month: 12, year: 2024 }, '12', '2024');
    change('year', '2026');
    expect(fixture.nativeElement.querySelector('.report-period').textContent).toBe('Dezembro de 2024');
  });

  it('shows zero totals and guidance only when there are no transactions', () => {
    initialize({ ...summary, income: '0.00', expenses: '0.00', balance: '0.00', transactionCount: 0, categories: [] });
    expect(fixture.nativeElement.querySelectorAll('dd')).toHaveLength(3);
    expect([...fixture.nativeElement.querySelectorAll('dd')].every((item: Element) => item.textContent === 'R$ 0,00')).toBe(true);
    expect(fixture.nativeElement.textContent).toContain('Nenhum lançamento neste período');
    expect(fixture.nativeElement.querySelector('.category-empty a').getAttribute('href')).toBe('#transactions');
    expect(fixture.nativeElement.querySelector('table')).toBeNull();
  });

  it('keeps a balanced month with transactions distinct from an empty month', () => {
    initialize({ ...summary, income: '80.00', balance: '0.00' });
    expect(fixture.nativeElement.textContent).not.toContain('Nenhum lançamento neste período');
    expect(fixture.nativeElement.textContent).toContain('R$ 0,00');
  });

  it('renders negative balances, fractional cents and amounts above the safe integer limit exactly', () => {
    initialize({ ...summary, income: '0.30', expenses: '9007199254740993.01', balance: '-9007199254740992.71' });
    expect(fixture.nativeElement.textContent).toContain('R$ 0,30');
    expect(fixture.nativeElement.textContent).toContain('R$ 9.007.199.254.740.993,01');
    expect(fixture.nativeElement.querySelector('dd:last-child')).not.toBeNull();
    expect(fixture.nativeElement.querySelectorAll('dd')[2].textContent).toBe('R$ -9.007.199.254.740.992,71');
    expect(fixture.nativeElement.querySelectorAll('dd')[2].classList.contains('report-expenses')).toBe(true);
  });

  it.each(['', '0', '-1', '2025.5', '10000', 'abc'])('rejects invalid year %s before querying', (year) => {
    initialize(); change('year', year); apply();
    expect(fixture.nativeElement.querySelector('#report-year').getAttribute('aria-invalid')).toBe('true');
    expect(fixture.nativeElement.textContent).toContain('Informe um ano de 1 a 9999');
    http.expectNone((request) => request.url === '/api/reports/monthly');
  });

  it('requires a selected month and clears its field error when corrected', () => {
    initialize(); change('month', ''); apply();
    expect(fixture.nativeElement.querySelector('#report-month').getAttribute('aria-invalid')).toBe('true');
    change('month', '12');
    expect(fixture.nativeElement.querySelector('#report-month').getAttribute('aria-invalid')).toBeNull();
    http.expectNone((request) => request.url === '/api/reports/monthly');
  });

  it('hides previous totals on failure and retries the applied period while preserving draft changes', () => {
    initialize(); change('month', '12'); apply();
    http.expectOne('/api/reports/monthly?month=12&year=2025').flush({}, { status: 503, statusText: 'Unavailable' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Não foi possível carregar o relatório');
    expect(fixture.nativeElement.textContent).not.toContain('Nenhum lançamento neste período');
    expect(fixture.nativeElement.querySelector('dl')).toBeNull();
    change('year', '2026');
    fixture.nativeElement.querySelector('.ledger-notice button').click();
    finish({ ...summary, month: 12 }, '12');
    expect(fixture.nativeElement.querySelector('#report-year').value).toBe('2026');
  });

  it('recovers from an unavailable calendar without using the browser date', () => {
    http.expectOne('/api/transactions/context').flush({}, { status: 503, statusText: 'Unavailable' });
    fixture.detectChanges();
    http.expectNone((request) => request.url === '/api/reports/monthly');
    expect(fixture.nativeElement.querySelector('dl')).toBeNull();
    fixture.nativeElement.querySelector('.ledger-notice button').click();
    initialize();
  });

  it('cancels obsolete requests on refresh and when leaving the section', () => {
    http.expectOne('/api/transactions/context').flush({ today: '2025-11-30', timeZone: 'America/Sao_Paulo' });
    const previous = http.expectOne('/api/reports/monthly?month=11&year=2025');
    fixture.componentInstance.load();
    expect(previous.cancelled).toBe(true);
    const current = http.expectOne('/api/reports/monthly?month=11&year=2025');
    fixture.destroy();
    expect(current.cancelled).toBe(true);
  });

  it('shows each category with separate income and expenses and the monthly totals', () => {
    initialize();
    const rows = fixture.nativeElement.querySelectorAll('tbody tr');
    expect(rows).toHaveLength(2);
    expect(rows[0].querySelector('th').textContent).toBe('Mercado');
    expect([...rows[0].querySelectorAll('td')].map((cell: Element) => cell.textContent)).toEqual(['R$ 0,00', 'R$ 80,00']);
    expect([...rows[1].querySelectorAll('td')].map((cell: Element) => cell.textContent)).toEqual(['R$ 1.000,00', 'R$ 0,00']);
    expect(fixture.nativeElement.querySelector('tfoot').textContent).toContain('R$ 1.000,00');
    expect(fixture.nativeElement.querySelector('tfoot').textContent).toContain('R$ 80,00');
    expect(fixture.nativeElement.querySelector('caption').textContent).toContain('Novembro de 2025');
    expect(fixture.nativeElement.querySelector('[role="region"]').getAttribute('tabindex')).toBe('0');
  });

  it('keeps categories with the same name separate and renders names as plain text with exact amounts', () => {
    const category = { categoryId: 7, categoryName: '<img src=x onerror=alert(1)>', income: '9007199254740993.01', expenses: '0.30', transactionCount: 2 };
    initialize({ ...summary, categories: [category, { ...category, categoryId: 8 }] });
    const rows = fixture.nativeElement.querySelectorAll('tbody tr');
    expect(rows).toHaveLength(2);
    expect(rows[0].querySelector('th').textContent).toBe(category.categoryName);
    expect(rows[0].querySelector('img')).toBeNull();
    expect(rows[0].textContent).toContain('R$ 9.007.199.254.740.993,01');
    expect(rows[0].textContent).toContain('R$ 0,30');
  });

  it('replaces groups on period changes and refreshes renamed or removed categories', () => {
    initialize(); change('month', '12'); apply();
    expect(fixture.nativeElement.querySelector('table')).toBeNull();
    finish({ ...summary, month: 12, categories: [{ ...summary.categories[0], categoryName: 'Alimentação' }] }, '12');
    expect(fixture.nativeElement.querySelector('tbody').textContent).not.toContain('Salário');
    change('year', '2026');
    fixture.componentInstance.load();
    finish({ ...summary, month: 12, categories: [{ ...summary.categories[0], categoryName: 'Mercado atualizado' }] }, '12');
    expect(fixture.nativeElement.querySelector('tbody').textContent).toContain('Mercado atualizado');
    expect(fixture.nativeElement.querySelector('#report-year').value).toBe('2026');
    fixture.componentInstance.load();
    finish({ ...summary, month: 12, income: '0.00', expenses: '0.00', balance: '0.00', transactionCount: 0, categories: [] }, '12');
    expect(fixture.nativeElement.querySelector('table')).toBeNull();
  });

  it('hides category totals after a failed refresh and restores them on retry', () => {
    initialize(); fixture.componentInstance.load();
    http.expectOne('/api/reports/monthly?month=11&year=2025').flush({}, { status: 503, statusText: 'Unavailable' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('table')).toBeNull();
    expect(fixture.nativeElement.textContent).not.toContain('Nenhum lançamento neste período');
    fixture.nativeElement.querySelector('.ledger-notice button').click(); finish();
    expect(fixture.nativeElement.querySelectorAll('tbody tr')).toHaveLength(2);
  });
});

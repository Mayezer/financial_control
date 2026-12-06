import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { App } from './app';

describe('App', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    localStorage.clear();
    delete document.documentElement.dataset['theme'];
    window.history.replaceState(null, '', '/');
    TestBed.configureTestingModule({
      imports: [App],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  it('opens categories through navigation and supports returning to the overview', () => {
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    window.history.replaceState(null, '', '/#categories');
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    fixture.detectChanges();
    http.expectOne('/api/categories').flush([]);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Categorias');
    expect(fixture.nativeElement.querySelector('a[aria-current="page"]').getAttribute('href')).toBe('#categories');

    window.history.replaceState(null, '', '/#main');
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Categorias');

    window.history.replaceState(null, '', '/#overview');
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Controle financeiro');
  });

  afterEach(() => {
    http.verify();
    localStorage.clear();
    delete document.documentElement.dataset['theme'];
    vi.restoreAllMocks();
  });

  it('toggles the theme and restores the saved preference', () => {
    localStorage.setItem('financial-control-theme', 'dark');
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    expect(document.documentElement.dataset['theme']).toBe('dark');
    fixture.nativeElement.querySelector('.theme-toggle').click();
    fixture.detectChanges();
    expect(document.documentElement.dataset['theme']).toBe('light');
    expect(localStorage.getItem('financial-control-theme')).toBe('light');
    expect(fixture.nativeElement.querySelector('.theme-toggle').getAttribute('aria-label')).toBe('Ativar tema escuro');
  });

  it('keeps the theme control usable when storage is unavailable', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('unavailable'); });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('unavailable'); });
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    fixture.nativeElement.querySelector('.theme-toggle').click();
    fixture.detectChanges();
    expect(document.documentElement.dataset['theme']).toBe(fixture.componentInstance.dark() ? 'dark' : 'light');
  });

  it('opens the mobile menu, keeps keyboard focus inside it and closes with Escape', () => {
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.componentInstance.compact.set(true);
    fixture.componentInstance.menuOpen.set(false);
    fixture.detectChanges();
    const toggle = fixture.nativeElement.querySelector('#menu-toggle');
    toggle.click(); fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(fixture.nativeElement.querySelector('#navigation').getAttribute('aria-modal')).toBe('true');
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(fixture.nativeElement.querySelector('.drawer-close'));
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(toggle);
  });

  it('opens receipts directly and reloads confirmed batches after navigation', () => {
    window.history.replaceState(null, '', '/#receipts');
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    http.expectOne('/api/receipt-batches').flush({ batches: [], timeZone: 'America/Sao_Paulo' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Comprovantes');
    expect(fixture.nativeElement.querySelector('a[aria-current="page"]').getAttribute('href')).toBe('#receipts');
    for (const hash of ['#overview', '#receipts']) {
      window.history.replaceState(null, '', '/' + hash);
      window.dispatchEvent(new HashChangeEvent('hashchange'));
      fixture.detectChanges();
    }
    http.expectOne('/api/receipt-batches').flush({ batches: [], timeZone: 'America/Sao_Paulo' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Comprovantes');
  });

  it('opens monthly reports directly, preserves the section on skip and reloads after navigation', () => {
    window.history.replaceState(null, '', '/#reports');
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    const load = (balance: string) => {
      http.expectOne('/api/transactions/context').flush({ today: '2026-12-04', timeZone: 'America/Sao_Paulo' });
      http.expectOne('/api/reports/monthly?month=12&year=2026').flush({
        month: 12, year: 2026, income: '1000.00', expenses: balance === '920.00' ? '80.00' : '0.00', balance, transactionCount: 2,
        categories: [{ categoryId: 7, categoryName: balance === '920.00' ? 'Original' : 'Renomeada', income: '1000.00', expenses: balance === '920.00' ? '80.00' : '0.00', transactionCount: 2 }],
      });
      fixture.detectChanges();
    };
    load('920.00');
    window.history.replaceState(null, '', '/#main');
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Relatório mensal');
    expect(fixture.nativeElement.querySelector('a[aria-current="page"]').getAttribute('href')).toBe('#reports');
    window.history.replaceState(null, '', '/#overview');
    window.dispatchEvent(new HashChangeEvent('hashchange')); fixture.detectChanges();
    window.history.replaceState(null, '', '/#reports');
    window.dispatchEvent(new HashChangeEvent('hashchange')); fixture.detectChanges();
    load('1000.00');
    expect(fixture.nativeElement.querySelectorAll('dd')[2].textContent).toBe('R$ 1.000,00');
    expect(fixture.nativeElement.querySelector('tbody').textContent).toContain('Renomeada');
  });

  it('opens transactions directly and preserves the section when skipping to content', () => {
    window.history.replaceState(null, '', '/#transactions');
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    http.match('/api/categories').forEach((request) => request.flush([]));
    http.expectOne('/api/transactions').flush([]);
    http.expectOne('/api/transactions/context').flush({ today: '2026-12-04', timeZone: 'America/Sao_Paulo' });
    window.history.replaceState(null, '', '/#main');
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Lançamentos');
    expect(fixture.nativeElement.querySelector('a[aria-current="page"]').getAttribute('href')).toBe('#transactions');
  });

  it('refreshes the ledger only after a transaction is confirmed and keeps the applied filters', () => {
    window.history.replaceState(null, '', '/#transactions');
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    http.match('/api/categories').forEach((request) => request.flush([{ id: 7, name: 'Mercado' }]));
    http.expectOne('/api/transactions/context').flush({ today: '2026-12-04', timeZone: 'America/Sao_Paulo' });
    http.expectOne('/api/transactions').flush([]);
    fixture.detectChanges();
    const change = (id: string, value: string) => {
      const input = fixture.nativeElement.querySelector(`#${id}`);
      input.value = value;
      input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input'));
      fixture.detectChanges();
    };
    change('filter-year', '2026');
    fixture.nativeElement.querySelector('app-transaction-list form').dispatchEvent(new Event('submit'));
    http.expectOne('/api/categories').flush([{ id: 7, name: 'Mercado' }]);
    http.expectOne('/api/transactions?year=2026').flush([]);
    change('transaction-type', 'EXPENSE'); change('transaction-amount', '80,00');
    change('transaction-category', '7'); change('transaction-date', '2026-12-04');
    fixture.nativeElement.querySelector('app-transactions form').dispatchEvent(new Event('submit'));
    http.expectOne('/api/transactions/context').flush({ today: '2026-12-04', timeZone: 'America/Sao_Paulo' });
    const creation = http.expectOne({ url: '/api/transactions', method: 'POST' });
    http.expectNone('/api/transactions?year=2026');
    creation.flush({ ...creation.request.body, id: 1 });
    http.expectOne('/api/categories').flush([{ id: 7, name: 'Mercado' }]);
    http.expectOne('/api/transactions?year=2026').flush([{ ...creation.request.body, id: 1, categoryName: 'Mercado' }]);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('table').textContent).toContain('R$ 80,00');
    expect(fixture.nativeElement.querySelector('#filter-year').value).toBe('2026');
  });

  it('shows that the connection is available after checking the backend', () => {
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Tudo pronto para começar');
  });

  it('shows a recoverable error and allows checking again', () => {
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness')
      .flush({ status: 'DOWN' }, { status: 503, statusText: 'Service Unavailable' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Conexão indisponível');

    fixture.nativeElement.querySelector('.connection-panel button').click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.connection-panel button').disabled).toBe(true);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Tudo pronto para começar');
  });
});

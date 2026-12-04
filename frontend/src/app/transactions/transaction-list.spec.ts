import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { TransactionList } from './transaction-list';

describe('TransactionList', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<TransactionList>;
  const categories = [{ id: 7, name: 'Mercado' }, { id: 8, name: 'Salário' }];
  const transaction = { id: 1, type: 'EXPENSE', amount: '9007199254740993.01', categoryId: 7,
    categoryName: 'Mercado', movementDate: '2026-11-30', description: '<script>compras</script>' };

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [TransactionList], providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(TransactionList);
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  function load(rows = [transaction], expected: Record<string, string> = {}): void {
    http.expectOne('/api/categories').flush(categories);
    const request = http.expectOne((request) => request.url === '/api/transactions');
    expect(request.request.method).toBe('GET');
    expect(Object.fromEntries(request.request.params.keys().map((key) => [key, request.request.params.get(key)]))).toEqual(expected);
    request.flush(rows);
    fixture.detectChanges();
  }

  function change(field: string, value: string): void {
    const input = fixture.nativeElement.querySelector(`#filter-${field}`);
    input.value = value;
    input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input'));
    fixture.detectChanges();
  }

  function apply(): void {
    fixture.nativeElement.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    fixture.detectChanges();
  }

  it('lists all transactions with exact BRL, calendar dates, current category names and escaped descriptions', () => {
    expect(fixture.nativeElement.textContent).toContain('Carregando extrato');
    expect(fixture.nativeElement.textContent).not.toContain('Nenhum lançamento encontrado');
    load();
    const text = fixture.nativeElement.textContent;
    expect(text).toContain('R$ 9.007.199.254.740.993,01');
    expect(text).toContain('30/11/2026');
    expect(text).toContain('Mercado');
    expect(text).toContain('Saída');
    expect(text).toContain('<script>compras</script>');
    expect(fixture.nativeElement.querySelector('script')).toBeNull();
    expect(fixture.nativeElement.querySelector('time').getAttribute('datetime')).toBe('2026-11-30');
  });

  it('combines all four filters and clearing restores the complete list', () => {
    load();
    change('month', '11'); change('year', '2026'); change('type', 'EXPENSE'); change('category', '7');
    apply();
    expect(fixture.nativeElement.querySelector('table')).toBeNull();
    load([transaction], { month: '11', year: '2026', type: 'EXPENSE', categoryId: '7' });
    fixture.componentInstance.clear();
    load();
    expect(fixture.nativeElement.querySelector('#filter-year').value).toBe('');
    expect(fixture.nativeElement.querySelector('#filter-category').value).toBe('');
  });

  it('shows an empty result with guidance when the requested filters have no records', () => {
    load();
    change('year', '2000'); apply();
    load([], { year: '2000' });
    expect(fixture.nativeElement.textContent).toContain('Nenhum lançamento encontrado');
    expect(fixture.nativeElement.textContent).toContain('Altere ou limpe os filtros');
    expect(fixture.nativeElement.querySelector('table')).toBeNull();
  });

  it.each(['0', '-1', '2026.5', '10000', 'abc'])('rejects invalid year %s before making a request', (year) => {
    load(); change('year', year); apply();
    expect(fixture.nativeElement.querySelector('#filter-year').getAttribute('aria-invalid')).toBe('true');
    expect(fixture.nativeElement.textContent).toContain('Informe um ano de 1 a 9999');
    http.expectNone('/api/transactions');
  });

  it('distinguishes failure from an empty list and retries the applied filters while preserving draft changes', () => {
    load(); change('year', '2025'); apply();
    const categoriesRequest = http.expectOne('/api/categories');
    http.expectOne('/api/transactions?year=2025').flush({}, { status: 503, statusText: 'Unavailable' });
    expect(categoriesRequest.cancelled).toBe(true);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Não foi possível carregar o extrato');
    expect(fixture.nativeElement.textContent).not.toContain('Nenhum lançamento encontrado');
    change('year', '2026');
    fixture.nativeElement.querySelector('.ledger-notice button').click();
    load([], { year: '2025' });
    expect(fixture.nativeElement.querySelector('#filter-year').value).toBe('2026');
  });

  it('cancels an obsolete query before a refresh so an older response cannot replace the new list', () => {
    const previousCategories = http.expectOne('/api/categories');
    const previousList = http.expectOne('/api/transactions');
    fixture.componentInstance.load();
    expect(previousCategories.cancelled).toBe(true);
    expect(previousList.cancelled).toBe(true);
    load([{ ...transaction, id: 2, type: 'INCOME', amount: '1000.00', description: '' }]);
    expect(fixture.nativeElement.textContent).toContain('Entrada');
    expect(fixture.nativeElement.textContent).toContain('Sem descrição');
  });

  it('cancels editing without a mutation and keeps the original row', () => {
    load(); fixture.nativeElement.querySelector('#transaction-edit-1').click(); fixture.detectChanges();
    http.expectOne('/api/categories').flush(categories);
    http.expectOne('/api/transactions/context').flush({ today: '2026-12-04', timeZone: 'America/Sao_Paulo' });
    fixture.detectChanges();
    fixture.nativeElement.querySelector('app-transaction-editor button[type="button"]').click(); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('app-transaction-editor')).toBeNull();
    expect(document.activeElement).toBe(fixture.nativeElement.querySelector('#transaction-edit-1'));
    expect(fixture.nativeElement.querySelector('table').textContent).toContain('R$ 9.007.199.254.740.993,01');
    http.expectNone('/api/transactions/1');
  });

  it('reloads applied filters after editing and a moved transaction leaves the filtered list', () => {
    load(); change('month', '11'); change('year', '2026'); apply();
    load([transaction], { month: '11', year: '2026' });
    change('year', '2025');
    fixture.nativeElement.querySelector('#transaction-edit-1').click(); fixture.detectChanges();
    http.expectOne('/api/categories').flush(categories);
    http.expectOne('/api/transactions/context').flush({ today: '2026-12-04', timeZone: 'America/Sao_Paulo' });
    fixture.detectChanges();
    const date = fixture.nativeElement.querySelector('#edit-date'); date.value = '2026-12-01'; date.dispatchEvent(new Event('input'));
    fixture.nativeElement.querySelector('app-transaction-editor form').dispatchEvent(new Event('submit'));
    http.expectOne('/api/transactions/context').flush({ today: '2026-12-04', timeZone: 'America/Sao_Paulo' });
    const update = http.expectOne({ url: '/api/transactions/1', method: 'PUT' });
    expect(fixture.nativeElement.querySelector('table')).not.toBeNull();
    update.flush({ ...update.request.body, id: 1 });
    load([], { month: '11', year: '2026' });
    expect(fixture.nativeElement.textContent).toContain('Lançamento atualizado.');
    expect(fixture.nativeElement.textContent).toContain('Nenhum lançamento encontrado');
    expect(fixture.nativeElement.querySelector('#filter-year').value).toBe('2025');
  });

  it('removes a row from the ledger only after confirmed deletion', () => {
    load(); fixture.nativeElement.querySelector('#transaction-delete-1').click(); fixture.detectChanges();
    fixture.nativeElement.querySelector('.danger-button').click();
    expect(fixture.nativeElement.querySelector('table')).not.toBeNull();
    http.expectOne({ url: '/api/transactions/1', method: 'DELETE' }).flush(null, { status: 204, statusText: 'No Content' });
    load([]);
    expect(fixture.nativeElement.textContent).toContain('Lançamento excluído.');
  });

});

import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Transactions } from './transactions';

describe('Transactions', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<Transactions>;
  const context = { today: '2026-12-04', timeZone: 'America/Sao_Paulo' };

  beforeEach(() => {
    sessionStorage.clear();
    TestBed.configureTestingModule({
      imports: [Transactions], providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Transactions);
    fixture.detectChanges();
  });

  afterEach(() => { http.verify(); sessionStorage.clear(); });

  function load(categories = [{ id: 7, name: 'Alimentação' }]): void {
    http.expectOne('/api/categories').flush(categories);
    http.expectOne('/api/transactions/context').flush(context);
    fixture.detectChanges();
  }

  function change(id: string, value: string): void {
    const input = fixture.nativeElement.querySelector(`#transaction-${id}`);
    input.value = value;
    input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input'));
    fixture.detectChanges();
  }

  function fill(type = 'EXPENSE', amount = '80,00'): void {
    change('type', type);
    change('amount', amount);
    change('category', '7');
    change('date', '2026-12-04');
  }

  function submit(): void {
    fixture.nativeElement.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    fixture.detectChanges();
  }

  it('waits for the backend calendar and guides creating the first category without allowing a save', () => {
    expect(fixture.nativeElement.textContent).toContain('Carregando categorias e data atual');
    load([]);
    expect(fixture.nativeElement.textContent).toContain('Crie sua primeira categoria');
    expect(fixture.nativeElement.querySelector('a[href="#categories"]')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('fieldset').disabled).toBe(true);
    submit();
    http.expectNone('/api/transactions');
  });

  it.each([['INCOME', '1000,00', '1000.00', 'Entrada'], ['EXPENSE', '80,00', '80.00', 'Saída']])
  ('saves %s in exact BRL and only confirms after the API response', (type, amount, exact, label) => {
    load();
    expect(fixture.nativeElement.querySelector('#transaction-date').max).toBe(context.today);
    fill(type, amount);
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    submit();
    const request = http.expectOne({ method: 'POST', url: '/api/transactions' });
    expect(request.request.headers.get('Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
    expect(request.request.body).toEqual({ type, amount: exact, categoryId: 7, movementDate: '2026-12-04', description: '' });
    expect(fixture.nativeElement.textContent).not.toContain('Lançamento salvo');
    request.flush({ ...request.request.body, id: 1 });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Lançamento salvo');
    expect(fixture.nativeElement.textContent).toContain(label);
    expect(fixture.componentInstance.form().amount).toBe('');
  });

  it('identifies each missing required field without sending a creation', () => {
    load();
    submit();
    expect(fixture.nativeElement.querySelectorAll('[aria-invalid="true"]').length).toBe(4);
    http.expectNone('/api/transactions');
  });

  it.each(['0', '-1', 'abc', '1,001'])('identifies the invalid amount %s on its field', (value) => {
    load();
    fill('EXPENSE', value);
    submit();
    expect(fixture.nativeElement.querySelector('#transaction-amount-error').textContent).toContain('maior que zero');
    http.expectNone('/api/transactions');
  });

  it('rejects a nonexistent calendar date on the date field', () => {
    load();
    fill();
    change('date', '2026-02-31');
    submit();
    expect(fixture.nativeElement.querySelector('#transaction-date-error').textContent).toContain('data válida');
    http.expectNone('/api/transactions');
  });

  it('uses a fresh backend day to reject tomorrow regardless of the browser timezone', () => {
    load();
    fill();
    change('date', '2026-12-05');
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#transaction-date-error').textContent).toContain('futuro');
    http.expectNone('/api/transactions');
    expect(fixture.componentInstance.saving()).toBe(false);
  });

  it('accepts the new local day when the form stayed open across midnight', () => {
    load();
    fill();
    change('date', '2026-12-05');
    submit();
    http.expectOne('/api/transactions/context').flush({ ...context, today: '2026-12-05' });
    const request = http.expectOne('/api/transactions');
    request.flush({ ...request.request.body, id: 2 });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Lançamento salvo');
  });

  it('shows backend field errors and preserves input and optional description', () => {
    load();
    fill();
    change('description', "Café d'água");
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    const request = http.expectOne('/api/transactions');
    expect(request.request.body.description).toBe("Café d'água");
    request.flush({ fields: { categoryId: 'Selecione uma categoria existente.' } }, { status: 400, statusText: 'Bad Request' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#transaction-category-error').textContent).toContain('categoria existente');
    expect(fixture.componentInstance.form().amount).toBe('80,00');
    expect(fixture.componentInstance.form().description).toBe("Café d'água");
  });

  it('does not claim success when creation cannot be confirmed and retains the entire form', () => {
    load();
    fill();
    const before = fixture.componentInstance.form();
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    http.expectOne('/api/transactions').flush({}, { status: 503, statusText: 'Service Unavailable' });
    fixture.detectChanges();
    expect(fixture.componentInstance.form()).toEqual(before);
    expect(fixture.nativeElement.textContent).toContain('Não foi possível confirmar');
    expect(fixture.nativeElement.textContent).not.toContain('Lançamento salvo');
  });

  it('does not send a creation when the current day cannot be refreshed', () => {
    load();
    fill();
    submit();
    http.expectOne('/api/transactions/context').flush({}, { status: 503, statusText: 'Service Unavailable' });
    fixture.detectChanges();
    expect(fixture.componentInstance.saving()).toBe(false);
    expect(fixture.componentInstance.form().amount).toBe('80,00');
    expect(fixture.nativeElement.textContent).toContain('Não foi possível verificar a data atual');
    http.expectNone('/api/transactions');
  });

  it('retries a lost response with the same identity and payload and blocks edits and double clicks', () => {
    load();
    fill();
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    const first = http.expectOne('/api/transactions');
    const key = first.request.headers.get('Idempotency-Key');
    const input = first.request.body;
    first.error(new ProgressEvent('error'));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('fieldset').disabled).toBe(true);
    expect(fixture.nativeElement.textContent).toContain('Confirmar lançamento pendente');
    change('amount', '90,00');
    expect(fixture.componentInstance.form().amount).toBe('80,00');
    submit();
    http.expectNone('/api/transactions');
    fixture.componentInstance.retry();
    fixture.componentInstance.retry();
    const retry = http.expectOne('/api/transactions');
    expect(retry.request.headers.get('Idempotency-Key')).toBe(key);
    expect(retry.request.body).toEqual(input);
    retry.flush({ ...input, id: 4 });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Lançamento salvo');
    expect(sessionStorage.getItem('financial-control.pending-transaction')).toBeNull();
    expect(fixture.nativeElement.querySelector('fieldset').disabled).toBe(false);
  });

  it('recovers the original attempt after recreating the page, even if the calendar is unavailable', () => {
    load();
    fill();
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    const first = http.expectOne('/api/transactions');
    const key = first.request.headers.get('Idempotency-Key');
    const input = first.request.body;
    fixture.destroy();
    expect(first.cancelled).toBe(true);
    fixture = TestBed.createComponent(Transactions);
    fixture.detectChanges();
    const calendar = http.expectOne('/api/transactions/context');
    http.expectOne('/api/categories').flush({}, { status: 503, statusText: 'Unavailable' });
    expect(calendar.cancelled).toBe(true);
    expect(fixture.componentInstance.form().amount).toBe('80.00');
    fixture.componentInstance.retry();
    http.expectNone('/api/transactions/context');
    const retry = http.expectOne('/api/transactions');
    expect(retry.request.headers.get('Idempotency-Key')).toBe(key);
    expect(retry.request.body).toEqual(input);
    retry.flush({ ...input, id: 4 });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Lançamento salvo');
  });

  it('uses a new identity for a deliberate second transaction with identical data', () => {
    load();
    fill();
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    const first = http.expectOne('/api/transactions');
    const key = first.request.headers.get('Idempotency-Key');
    const input = first.request.body;
    first.flush({ ...input, id: 1 });
    fixture.detectChanges();
    fill();
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    const second = http.expectOne('/api/transactions');
    expect(second.request.body).toEqual(input);
    expect(second.request.headers.get('Idempotency-Key')).not.toBe(key);
    second.flush({ ...input, id: 2 });
  });

  it('explains a conflict without claiming success and allows reviewing the form', () => {
    load();
    fill();
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    http.expectOne('/api/transactions').flush({}, { status: 409, statusText: 'Conflict' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('já foi usada com outros dados');
    expect(fixture.nativeElement.textContent).not.toContain('Lançamento salvo');
    expect(fixture.componentInstance.form().amount).toBe('80,00');
    expect(fixture.componentInstance.pending()).toBeNull();
  });

  it('never submits if the pending attempt cannot be stored', () => {
    load();
    fill();
    const storage = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Storage unavailable'); });
    try {
      submit();
      http.expectOne('/api/transactions/context').flush(context);
      fixture.detectChanges();
      http.expectNone('/api/transactions');
      expect(fixture.nativeElement.textContent).toContain('Nenhum lançamento foi enviado');
      expect(fixture.componentInstance.saving()).toBe(false);
    } finally { storage.mockRestore(); }
  });

  it('keeps a timed out request available for a safe retry', () => {
    load();
    fill();
    vi.useFakeTimers();
    try {
      submit();
      http.expectOne('/api/transactions/context').flush(context);
      const request = http.expectOne('/api/transactions');
      vi.advanceTimersByTime(15000);
      expect(request.cancelled).toBe(true);
      expect(fixture.componentInstance.saving()).toBe(false);
      expect(fixture.componentInstance.pending()?.key).toBe(request.request.headers.get('Idempotency-Key'));
    } finally { vi.useRealTimers(); }
  });

  it('unlocks a confirmed form even if storage cleanup becomes unavailable', () => {
    load();
    fill();
    submit();
    http.expectOne('/api/transactions/context').flush(context);
    const request = http.expectOne('/api/transactions');
    const storage = vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => { throw new Error('Storage unavailable'); });
    try {
      request.flush({ ...request.request.body, id: 1 });
      fixture.detectChanges();
      expect(fixture.componentInstance.pending()).toBeNull();
      expect(fixture.nativeElement.querySelector('fieldset').disabled).toBe(false);
      expect(fixture.componentInstance.form().amount).toBe('');
      expect(fixture.nativeElement.textContent).toContain('Lançamento salvo');
    } finally { storage.mockRestore(); }
  });

  it('distinguishes a loading failure from the empty state and recovers with fresh categories', () => {
    const pendingContext = http.expectOne('/api/transactions/context');
    http.expectOne('/api/categories').flush({}, { status: 503, statusText: 'Service Unavailable' });
    expect(pendingContext.cancelled).toBe(true);
    http.expectNone('/api/transactions');
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Não foi possível preparar');
    expect(fixture.nativeElement.textContent).not.toContain('Crie sua primeira categoria');
    fixture.nativeElement.querySelector('.transaction-heading button').click();
    load([{ id: 7, name: 'Mercado' }]);
    expect(fixture.nativeElement.querySelector('#transaction-category').textContent).toContain('Mercado');
    expect(fixture.nativeElement.querySelector('fieldset').disabled).toBe(false);
  });
});

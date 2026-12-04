import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { TransactionEditor } from './transaction-editor';

describe('TransactionEditor', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<TransactionEditor>;
  const transaction = { id: 1, type: 'EXPENSE', amount: '9007199254740993.01', categoryId: 7,
    categoryName: 'Mercado', movementDate: '2026-11-30', description: '<script>compras</script>' };
  const categories = [{ id: 7, name: 'Mercado' }, { id: 8, name: 'Transporte' }];
  const context = { today: '2026-12-04', timeZone: 'America/Sao_Paulo' };

  beforeEach(() => {
    TestBed.configureTestingModule({ imports: [TransactionEditor], providers: [provideHttpClient(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(TransactionEditor);
    fixture.componentRef.setInput('transaction', transaction);
  });
  afterEach(() => http.verify());

  function open(mode = 'edit'): void {
    fixture.componentRef.setInput('mode', mode);
    fixture.detectChanges();
    if (mode === 'edit') {
      http.expectOne('/api/categories').flush(categories);
      http.expectOne('/api/transactions/context').flush(context);
      fixture.detectChanges();
    }
  }
  function change(id: string, value: string): void {
    const input = fixture.nativeElement.querySelector(`#edit-${id}`);
    input.value = value;
    input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input'));
    fixture.detectChanges();
  }
  function save(): void {
    fixture.nativeElement.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    fixture.detectChanges();
  }

  it('prefills every field without losing decimals or interpreting markup', () => {
    open();
    expect(fixture.nativeElement.querySelector('#edit-amount').value).toBe('9007199254740993,01');
    expect(fixture.nativeElement.querySelector('#edit-category').value).toBe('7');
    expect(fixture.nativeElement.querySelector('#edit-date').value).toBe('2026-11-30');
    expect(fixture.nativeElement.querySelector('#edit-description').value).toBe(transaction.description);
    expect(fixture.nativeElement.querySelector('script')).toBeNull();
  });

  it('saves all corrected fields once and emits completion only after the server confirms', () => {
    open();
    const completed = vi.fn(); fixture.componentInstance.completed.subscribe(completed);
    change('type', 'INCOME'); change('amount', '0,10'); change('category', '8'); change('date', '2026-12-01');
    change('description', 'Correção'); save(); save();
    http.expectOne('/api/transactions/context').flush(context);
    const update = http.expectOne({ url: '/api/transactions/1', method: 'PUT' });
    expect(update.request.body).toEqual({ type: 'INCOME', amount: '0.10', categoryId: 8,
      movementDate: '2026-12-01', description: 'Correção' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('fieldset').disabled).toBe(true);
    expect(completed).not.toHaveBeenCalled();
    update.flush({ ...update.request.body, id: 1 });
    expect(completed).toHaveBeenCalledOnce();
  });

  it.each(['0', '-1', 'letras', '1,001'])('rejects invalid amount %s without sending a mutation', (value) => {
    open(); change('amount', value); save();
    expect(fixture.nativeElement.querySelector('#edit-amount').getAttribute('aria-invalid')).toBe('true');
    http.expectNone('/api/transactions/1');
  });

  it('refreshes the application calendar and rejects future dates', () => {
    open(); change('date', '2026-12-05'); save();
    http.expectOne('/api/transactions/context').flush(context);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('A data não pode estar no futuro');
    http.expectNone('/api/transactions/1');
  });

  it('keeps corrections and displays backend field errors', () => {
    open(); change('amount', '80,00'); save();
    http.expectOne('/api/transactions/context').flush(context);
    http.expectOne('/api/transactions/1').flush({ fields: { categoryId: 'Selecione uma categoria existente.' } },
      { status: 400, statusText: 'Bad Request' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#edit-amount').value).toBe('80,00');
    expect(fixture.nativeElement.querySelector('#edit-category').getAttribute('aria-invalid')).toBe('true');
  });

  it('preserves corrections and offers a retry after reference loading fails', () => {
    fixture.componentRef.setInput('mode', 'edit'); fixture.detectChanges();
    const calendar = http.expectOne('/api/transactions/context');
    http.expectOne('/api/categories').flush({}, { status: 503, statusText: 'Unavailable' });
    expect(calendar.cancelled).toBe(true);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Não foi possível preparar a edição');
    fixture.componentInstance.load();
    http.expectOne('/api/categories').flush(categories);
    http.expectOne('/api/transactions/context').flush(context);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#edit-amount').value).toBe('9007199254740993,01');
  });

  it.each([0, 503, 404])('does not confirm an edit after HTTP %s and keeps the values', (status) => {
    open(); const completed = vi.fn(); fixture.componentInstance.completed.subscribe(completed);
    change('amount', '80,00'); save(); http.expectOne('/api/transactions/context').flush(context);
    const request = http.expectOne('/api/transactions/1');
    if (status === 0) request.error(new ProgressEvent('error'));
    else request.flush({}, { status, statusText: 'Failure' });
    fixture.detectChanges();
    expect(completed).not.toHaveBeenCalled();
    expect(fixture.nativeElement.querySelector('#edit-amount').value).toBe('80,00');
    expect(fixture.nativeElement.textContent).toContain(status === 404 ? 'não existe mais' : 'Não foi possível confirmar');
  });

  it('does not send an update when the fresh calendar cannot be checked', () => {
    open(); save();
    http.expectOne('/api/transactions/context').flush({}, { status: 503, statusText: 'Unavailable' });
    http.expectNone('/api/transactions/1');
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Não foi possível verificar a data atual');
  });

  it('requires an explicit delete confirmation and cancel sends no request', () => {
    open('delete'); const cancelled = vi.fn(); fixture.componentInstance.cancelled.subscribe(cancelled);
    expect(fixture.nativeElement.textContent).toContain('R$ 9.007.199.254.740.993,01');
    expect(fixture.nativeElement.querySelector('script')).toBeNull();
    http.expectNone('/api/transactions/1');
    fixture.nativeElement.querySelector('button').click();
    expect(cancelled).toHaveBeenCalledOnce();
  });

  it('guards repeated delete clicks and waits for success before completion', () => {
    open('delete'); const completed = vi.fn(); fixture.componentInstance.completed.subscribe(completed);
    fixture.nativeElement.querySelector('.danger-button').click(); fixture.componentInstance.delete();
    const request = http.expectOne({ url: '/api/transactions/1', method: 'DELETE' });
    expect(completed).not.toHaveBeenCalled();
    request.flush(null, { status: 204, statusText: 'No Content' });
    expect(completed).toHaveBeenCalledOnce();
  });

  it('keeps the delete confirmation available after a failure', () => {
    open('delete'); const completed = vi.fn(); fixture.componentInstance.completed.subscribe(completed);
    fixture.componentInstance.delete();
    http.expectOne('/api/transactions/1').flush({}, { status: 503, statusText: 'Unavailable' });
    fixture.detectChanges();
    expect(completed).not.toHaveBeenCalled();
    expect(fixture.nativeElement.querySelector('.danger-button').disabled).toBe(false);
    expect(fixture.nativeElement.textContent).toContain('Não foi possível confirmar');
  });
});

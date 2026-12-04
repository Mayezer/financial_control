import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Categories } from './categories';

describe('Categories', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<Categories>;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [Categories],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Categories);
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  function load(categories: { id: number; name: string }[] = []): void {
    http.expectOne('/api/categories').flush(categories);
    fixture.detectChanges();
  }

  function enterName(value: string): void {
    const input: HTMLInputElement = fixture.nativeElement.querySelector('input');
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function submit(): void {
    fixture.nativeElement.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    fixture.detectChanges();
  }

  it('guides the first category and does not show an empty list while loading', () => {
    expect(fixture.nativeElement.textContent).toContain('Carregando categorias');
    expect(fixture.nativeElement.textContent).not.toContain('Crie sua primeira categoria');
    load();
    expect(fixture.nativeElement.textContent).toContain('Crie sua primeira categoria');
  });

  it('creates the first category and blocks repeated submissions while saving', () => {
    load();
    enterName('  Alimentação  ');
    submit();
    submit();
    expect(fixture.nativeElement.querySelector('button[type="submit"]').disabled).toBe(true);
    const request = http.expectOne({ method: 'POST', url: '/api/categories' });
    expect(request.request.body).toEqual({ name: 'Alimentação' });
    request.flush({ id: 7, name: 'Alimentação' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.category-card').textContent).toContain('Alimentação');
    expect(fixture.nativeElement.textContent).toContain('Categoria criada.');
    expect(fixture.nativeElement.querySelector('input').value).toBe('');
  });

  it.each(['', '   ', '\t\n', '\u00a0\u2003\ufeff'])('rejects a blank name %j without calling the API', (name) => {
    load();
    enterName(name);
    submit();
    http.expectNone((request) => request.method !== 'GET');
    expect(fixture.nativeElement.querySelector('input').getAttribute('aria-invalid')).toBe('true');
    expect(fixture.nativeElement.querySelector('#category-name-error').textContent).toContain('Informe o nome');
  });

  it('renames the selected category through its original identity and replaces its displayed name', () => {
    load([{ id: 7, name: 'Alimentação' }, { id: 9, name: 'Transporte' }]);
    fixture.nativeElement.querySelector('[aria-label="Renomear Alimentação"]').click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('input').value).toBe('Alimentação');
    enterName('Mercado');
    submit();
    const request = http.expectOne({ method: 'PUT', url: '/api/categories/7' });
    expect(request.request.body).toEqual({ name: 'Mercado' });
    request.flush({ id: 7, name: 'Mercado' });
    fixture.detectChanges();
    expect(fixture.componentInstance.categories()).toEqual([{ id: 7, name: 'Mercado' }, { id: 9, name: 'Transporte' }]);
    expect(fixture.nativeElement.textContent).not.toContain('Alimentação');
    expect(fixture.nativeElement.textContent).toContain('Categoria renomeada.');
  });

  it('cancels renaming without changing the category or sending a request', () => {
    load([{ id: 7, name: 'Alimentação' }]);
    fixture.nativeElement.querySelector('[aria-label="Renomear Alimentação"]').click();
    fixture.detectChanges();
    enterName('Mercado');
    const cancel: HTMLButtonElement = Array.from<HTMLButtonElement>(fixture.nativeElement.querySelectorAll('button'))
      .find((button) => button.textContent === 'Cancelar')!;
    cancel.click();
    fixture.detectChanges();
    http.expectNone((request) => request.method !== 'GET');
    expect(fixture.componentInstance.categories()).toEqual([{ id: 7, name: 'Alimentação' }]);
    expect(fixture.nativeElement.querySelector('input').value).toBe('');
  });

  it('identifies a backend name validation error on the input', () => {
    load();
    enterName('Alimentação');
    submit();
    http.expectOne('/api/categories').flush({ message: 'Informe o nome da categoria.', field: 'name' },
      { status: 400, statusText: 'Bad Request' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#category-name-error').textContent).toContain('Informe o nome');
    expect(fixture.nativeElement.querySelector('input').value).toBe('Alimentação');
  });

  it('preserves the form and current list when a rename cannot be confirmed', () => {
    load([{ id: 7, name: 'Alimentação' }]);
    fixture.nativeElement.querySelector('[aria-label="Renomear Alimentação"]').click();
    fixture.detectChanges();
    enterName('Mercado');
    submit();
    http.expectOne('/api/categories/7').flush({}, { status: 503, statusText: 'Service Unavailable' });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain('Não foi possível confirmar');
    expect(fixture.nativeElement.querySelector('input').value).toBe('Mercado');
    expect(fixture.componentInstance.categories()).toEqual([{ id: 7, name: 'Alimentação' }]);
    expect(fixture.componentInstance.saving()).toBe(false);
  });

  it('shows a list failure separately from the empty state and recovers on retry', () => {
    http.expectOne('/api/categories').flush({}, { status: 503, statusText: 'Service Unavailable' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Não foi possível carregar');
    expect(fixture.nativeElement.textContent).not.toContain('Crie sua primeira categoria');
    expect(fixture.nativeElement.querySelector('button[type="submit"]').disabled).toBe(true);
    fixture.nativeElement.querySelector('.category-list-heading button').click();
    fixture.detectChanges();
    load([{ id: 7, name: 'Mercado' }]);
    expect(fixture.nativeElement.querySelector('.category-card').textContent).toContain('Mercado');
    expect(fixture.nativeElement.querySelector('button[type="submit"]').disabled).toBe(false);
  });

  it('displays category names containing markup as text', () => {
    const name = "Café d'água <script>alert('teste')</script>";
    load([{ id: 7, name }]);
    expect(fixture.nativeElement.querySelector('.category-card h3').textContent).toBe(name);
    expect(fixture.nativeElement.querySelector('.category-card script')).toBeNull();
  });
});

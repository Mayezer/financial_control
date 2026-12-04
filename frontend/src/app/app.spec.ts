import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { App } from './app';

describe('App', () => {
  let http: HttpTestingController;

  beforeEach(() => {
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

  afterEach(() => http.verify());

  it('opens transactions directly and preserves the section when skipping to content', () => {
    window.history.replaceState(null, '', '/#transactions');
    const fixture = TestBed.createComponent(App);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    http.expectOne('/api/categories').flush([]);
    http.expectOne('/api/transactions/context').flush({ today: '2026-12-04', timeZone: 'America/Sao_Paulo' });
    window.history.replaceState(null, '', '/#main');
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('h1').textContent).toBe('Lançamentos');
    expect(fixture.nativeElement.querySelector('a[aria-current="page"]').getAttribute('href')).toBe('#transactions');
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

    fixture.nativeElement.querySelector('button').click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('button').disabled).toBe(true);
    http.expectOne('/api/actuator/health/readiness').flush({ status: 'UP' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Tudo pronto para começar');
  });
});

import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { App } from './app';

describe('App', () => {
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [App],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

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

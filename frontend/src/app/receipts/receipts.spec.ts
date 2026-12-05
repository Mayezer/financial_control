import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Receipts } from './receipts';
import { ReceiptBatch } from './receipt.service';

describe('Receipts', () => {
  let http: HttpTestingController;
  const saved: ReceiptBatch = {
    id: 'synthetic-batch', status: 'WAITING', totalBytes: 500,
    uploadConfirmedAt: '2026-12-05T12:00:00Z', originalsExpireAt: '2026-12-12T12:00:00Z', originalsAvailable: true,
    files: [{ id: 'synthetic-file', position: 1, filename: '<script>fake</script>.pdf', mediaType: 'application/pdf',
      sizeBytes: 500, pageCount: 1, sha256: 'a'.repeat(64), stored: true }],
  };

  beforeEach(() => {
    TestBed.configureTestingModule({ imports: [Receipts], providers: [provideHttpClient(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());

  function setup(batches: ReceiptBatch[] = []) {
    const fixture = TestBed.createComponent(Receipts);
    http.expectOne('/api/receipt-batches').flush({ batches, timeZone: 'America/Sao_Paulo' });
    fixture.detectChanges();
    return fixture;
  }

  it('renders an empty list and validates selection before uploading', () => {
    const fixture = setup();
    fixture.componentInstance.upload(new Event('submit'), fixture.nativeElement.querySelector('input'));
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Seu primeiro lote');
    expect(fixture.nativeElement.textContent).toContain('Selecione de 1 a 10');
    http.expectNone((request) => request.method === 'POST');
  });

  it('sends the original files together once and confirms only after the response', () => {
    const fixture = setup();
    const component = fixture.componentInstance;
    const file = new File(['synthetic'], 'receipt.pdf', { type: 'application/pdf' });
    component.files.set([file]);
    const input = fixture.nativeElement.querySelector('input');
    component.upload(new Event('submit'), input);
    component.upload(new Event('submit'), input);
    const request = http.expectOne('/api/receipt-batches');
    expect(request.request.headers.get('X-Receipt-Upload')).toBe('1');
    expect(request.request.body.getAll('files')).toEqual([file]);
    expect(component.notice()).toBe('');
    expect(component.batches()).toEqual([]);
    expect(component.saving()).toBe(true);
    request.flush(saved);
    fixture.detectChanges();
    expect(component.notice()).toContain('Envio confirmado');
    expect(component.files()).toEqual([]);
    expect(fixture.nativeElement.textContent).toContain('12/12/2026, 09:00');
    expect(fixture.nativeElement.querySelector('script')).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('<script>fake</script>.pdf');
  });

  it('preserves the files and shows the rejected document position', () => {
    const fixture = setup();
    fixture.componentInstance.files.set([new File(['bad'], 'broken.png')]);
    fixture.componentInstance.upload(new Event('submit'), fixture.nativeElement.querySelector('input'));
    http.expectOne('/api/receipt-batches').flush({ message: 'Arquivo corrompido.', filePosition: 1 }, { status: 400, statusText: 'Bad Request' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Arquivo 1: Arquivo corrompido.');
    expect(fixture.componentInstance.files()).toHaveLength(1);
    expect(fixture.componentInstance.batches()).toEqual([]);
  });

  it('requires a successful list refresh after an uncertain response and never resends automatically', () => {
    const fixture = setup();
    const component = fixture.componentInstance;
    component.files.set([new File(['test'], 'receipt.pdf')]);
    component.upload(new Event('submit'), fixture.nativeElement.querySelector('input'));
    http.expectOne('/api/receipt-batches').flush(null, { status: 503, statusText: 'Unavailable' });
    component.upload(new Event('submit'), fixture.nativeElement.querySelector('input'));
    http.expectNone((request) => request.method === 'POST');
    expect(component.mustRefresh()).toBe(true);
    component.load();
    http.expectOne('/api/receipt-batches').flush({ batches: [saved], timeZone: 'America/Sao_Paulo' });
    expect(component.mustRefresh()).toBe(false);
    expect(component.batches()).toEqual([saved]);
  });

  it('shows expiry using the backend availability and recovers a failed list', () => {
    const fixture = TestBed.createComponent(Receipts);
    http.expectOne('/api/receipt-batches').flush(null, { status: 503, statusText: 'Unavailable' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Não foi possível carregar os lotes');
    fixture.componentInstance.load();
    http.expectOne('/api/receipt-batches').flush({ batches: [{ ...saved, originalsAvailable: false }], timeZone: 'America/Sao_Paulo' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Originais expirados. Envie os arquivos novamente.');
    expect(fixture.nativeElement.querySelector('a[download]')).toBeNull();
  });

  it('rejects excessive count, incompatible extension, empty files and excessive file/batch bytes locally', () => {
    const fixture = setup();
    const component = fixture.componentInstance;
    const small = new File(['test'], 'receipt.pdf');
    const large = new File([new Uint8Array(10 * 1024 * 1024)], 'receipt.pdf');
    for (const files of [Array(11).fill(small), [new File(['test'], 'a.txt')], [new File([], 'a.png')],
      [new File([new Uint8Array(10 * 1024 * 1024 + 1)], 'large.pdf')], Array(6).fill(large)]) {
      component.files.set(files);
      component.upload(new Event('submit'), fixture.nativeElement.querySelector('input'));
      expect(component.error()).not.toBe('');
    }
    http.expectNone((request) => request.method === 'POST');
  });
});

import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Receipts } from './receipts';
import { ReceiptAttempt, ReceiptBatch } from './receipt.service';

describe('Receipts', () => {
  let http: HttpTestingController;
  const saved: ReceiptBatch = {
    id: 'synthetic-batch', status: 'WAITING', totalBytes: 500,
    uploadConfirmedAt: '2026-12-05T12:00:00Z', originalsExpireAt: '2026-12-12T12:00:00Z', originalsAvailable: true,
    attempts: [],
    files: [{ id: 'synthetic-file', position: 1, filename: '<script>fake</script>.pdf', mediaType: 'application/pdf',
      sizeBytes: 500, pageCount: 1, sha256: 'a'.repeat(64), stored: true }],
  };
  const attempt: ReceiptAttempt = {
    id: 'attempt-uuid', status: 'PROCESSING', stage: 'READING_VALIDATING', startedAt: '2026-12-05T12:00:01Z',
    finishedAt: null, originalId: 'synthetic-file', cause: null, action: 'NONE', processed: 0, issues: [],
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

  it('polls active attempts without hiding progress and stops after validation or destruction', () => {
    vi.useFakeTimers();
    try {
      const fixture = setup([{ ...saved, status: 'PROCESSING', attempts: [attempt] }]);
      expect(fixture.nativeElement.textContent).toContain('Em processamento');
      expect(fixture.nativeElement.textContent).toContain('Lendo e validando: <script>fake</script>.pdf');
      vi.advanceTimersByTime(2000);
      expect(fixture.componentInstance.loading()).toBe(false);
      http.expectOne('/api/receipt-batches').flush({ batches: [{ ...saved,
        attempts: [{ ...attempt, status: 'VALIDATED', stage: 'AWAITING_PUBLICATION', processed: 1,
          finishedAt: '2026-12-05T12:00:02Z', originalId: null }] }], timeZone: 'America/Sao_Paulo' });
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('Leitura validada. Aguardando geração');
      expect(fixture.nativeElement.textContent).not.toContain('Concluído');
      expect(fixture.nativeElement.querySelector('a[download]')).toBeNull();
      vi.advanceTimersByTime(4000);
      http.expectNone('/api/receipt-batches');
      fixture.destroy();
      vi.advanceTimersByTime(2000);
      http.expectNone('/api/receipt-batches');
    } finally { vi.useRealTimers(); }
  });

  it('shows file-specific field issues and requires new upload for content errors', () => {
    const fixture = setup([{ ...saved, status: 'FAILED', attempts: [{ ...attempt, status: 'FAILED', action: 'NEW_UPLOAD',
      cause: 'DOCUMENT_REJECTED', processed: 1, issues: [{ originalId: 'synthetic-file', field: 'AMOUNT', code: 'MISSING',
        failureType: 'CONTENT', message: 'Valor total ausente.' }] }] }]);
    expect(fixture.nativeElement.textContent).toContain('Falhou');
    expect(fixture.nativeElement.textContent).toContain('<script>fake</script>.pdf: Valor total ausente. (MISSING)');
    expect(fixture.nativeElement.textContent).toContain('Envie um novo lote');
    expect(fixture.nativeElement.querySelector('script')).toBeNull();
  });

  it('distinguishes interruption and technical guidance while respecting expired originals', () => {
    const fixture = setup([{ ...saved, status: 'INTERRUPTED', attempts: [{ ...attempt, status: 'INTERRUPTED',
      action: 'REPROCESS', cause: 'PROCESS_STOPPED' }] }]);
    expect(fixture.nativeElement.textContent).toContain('Interrompido');
    expect(fixture.nativeElement.textContent).toContain('Os originais permitem reprocessamento');
    fixture.componentInstance.batches.update((batches) => batches.map((batch) => ({ ...batch, originalsAvailable: false })));
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Envie um novo lote');
    expect(fixture.nativeElement.textContent).not.toContain('Os originais permitem reprocessamento');
  });

  it('stops polling on query failure and lets the user recover without resending the upload', () => {
    vi.useFakeTimers();
    try {
      const fixture = setup([saved]);
      vi.advanceTimersByTime(2000);
      http.expectOne('/api/receipt-batches').flush(null, { status: 503, statusText: 'Unavailable' });
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('Não foi possível carregar os lotes');
      vi.advanceTimersByTime(4000);
      http.expectNone('/api/receipt-batches');
      fixture.componentInstance.load();
      http.expectOne('/api/receipt-batches').flush({ batches: [], timeZone: 'America/Sao_Paulo' });
      expect(fixture.componentInstance.loadError()).toBe(false);
      fixture.destroy();
    } finally { vi.useRealTimers(); }
  });

  it('preserves a new upload when an older background query responds later', () => {
    vi.useFakeTimers();
    try {
      const fixture = setup([saved]);
      vi.advanceTimersByTime(2000);
      const older = http.expectOne('/api/receipt-batches');
      fixture.componentInstance.files.set([new File(['test'], 'new.pdf')]);
      fixture.componentInstance.upload(new Event('submit'), fixture.nativeElement.querySelector('input'));
      http.expectOne('/api/receipt-batches').flush({ ...saved, id: 'new-batch' });
      older.flush({ batches: [saved], timeZone: 'America/Sao_Paulo' });
      expect(fixture.componentInstance.batches().map((batch) => batch.id)).toEqual(['new-batch', saved.id]);
      fixture.destroy();
    } finally { vi.useRealTimers(); }
  });

  it('does not let an old query clear uncertain-upload recovery', () => {
    vi.useFakeTimers();
    try {
      const fixture = setup([saved]);
      vi.advanceTimersByTime(2000);
      const older = http.expectOne('/api/receipt-batches');
      fixture.componentInstance.files.set([new File(['test'], 'new.pdf')]);
      fixture.componentInstance.upload(new Event('submit'), fixture.nativeElement.querySelector('input'));
      http.expectOne('/api/receipt-batches').flush(null, { status: 503, statusText: 'Unavailable' });
      older.flush({ batches: [saved], timeZone: 'America/Sao_Paulo' });
      expect(fixture.componentInstance.mustRefresh()).toBe(true);
      fixture.destroy();
    } finally { vi.useRealTimers(); }
  });
});

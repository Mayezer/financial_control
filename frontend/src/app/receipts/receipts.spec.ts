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
    attempts: [], spreadsheet: null,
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

  it('polls reading and legacy validated attempts until publication or destruction', () => {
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
      vi.advanceTimersByTime(2000);
      http.expectOne('/api/receipt-batches').flush({ batches: [{ ...saved, status: 'COMPLETED',
        attempts: [{ ...attempt, status: 'COMPLETED', stage: 'PUBLISHING', processed: 1 }],
        spreadsheet: { publishedAt: '2026-12-05T12:00:02Z', expiresAt: '2026-12-12T12:00:02Z',
          sizeBytes: 5000, sha256: 'b'.repeat(64), available: true } }], timeZone: 'America/Sao_Paulo' });
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('Concluído');
      expect(fixture.nativeElement.textContent).toContain('Baixar planilha XLSX');
      vi.advanceTimersByTime(2000);
      http.expectNone('/api/receipt-batches');
      fixture.destroy();
      vi.advanceTimersByTime(2000);
      http.expectNone('/api/receipt-batches');
    } finally { vi.useRealTimers(); }
  });

  function completed(): ReceiptBatch {
    return { ...saved, status: 'COMPLETED', originalsAvailable: false,
      attempts: [{ ...attempt, status: 'COMPLETED', stage: 'PUBLISHING', processed: 1 }],
      spreadsheet: { publishedAt: '2026-12-05T12:00:02Z', expiresAt: '2026-12-12T12:00:02Z',
        sizeBytes: 5000, sha256: 'b'.repeat(64), available: true } };
  }

  it('downloads the complete workbook once even when originals expired', () => {
    const fixture = setup([completed()]);
    const create = vi.fn(() => 'blob:synthetic');
    const revoke = vi.fn();
    vi.stubGlobal('URL', { createObjectURL: create, revokeObjectURL: revoke });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    try {
      const component = fixture.componentInstance;
      component.download(completed());
      component.download(completed());
      const request = http.expectOne('/api/receipt-batches/synthetic-batch/spreadsheet');
      expect(request.request.responseType).toBe('blob');
      expect(component.downloading()).toBe('synthetic-batch');
      const blob = new Blob(['synthetic XLSX']);
      request.flush(blob);
      expect(create).toHaveBeenCalledWith(blob);
      expect(click).toHaveBeenCalledOnce();
      expect(revoke).toHaveBeenCalledWith('blob:synthetic');
      expect(component.downloading()).toBe('');
      expect(fixture.nativeElement.textContent).toContain('Planilha disponível até');
    } finally { click.mockRestore(); vi.unstubAllGlobals(); }
  });

  it('hides an expired workbook and never requests downloads for incomplete batches', () => {
    const batch = completed();
    batch.spreadsheet!.available = false;
    const fixture = setup([batch, saved]);
    fixture.componentInstance.download(batch);
    fixture.componentInstance.download(saved);
    expect(fixture.nativeElement.textContent).toContain('Planilha expirada. Envie um novo lote');
    expect(fixture.nativeElement.textContent).not.toContain('Baixar planilha XLSX');
    http.expectNone((request) => request.url.endsWith('/spreadsheet'));
  });

  it('handles expiry after listing without navigating away and refreshes availability', () => {
    const fixture = setup([completed()]);
    fixture.componentInstance.download(completed());
    http.expectOne('/api/receipt-batches/synthetic-batch/spreadsheet').flush(new Blob(), { status: 410, statusText: 'Gone' });
    const batch = completed();
    batch.spreadsheet!.available = false;
    http.expectOne('/api/receipt-batches').flush({ batches: [batch], timeZone: 'America/Sao_Paulo' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Planilha expirada');
    expect(fixture.componentInstance.downloading()).toBe('');
    expect(fixture.nativeElement.textContent).not.toContain('Baixar planilha XLSX');
  });

  it('keeps a published workbook available after a temporary download failure', () => {
    const fixture = setup([completed()]);
    fixture.componentInstance.download(completed());
    http.expectOne('/api/receipt-batches/synthetic-batch/spreadsheet').flush(new Blob(), { status: 503, statusText: 'Unavailable' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Não foi possível baixar a planilha');
    expect(fixture.nativeElement.textContent).toContain('Baixar planilha XLSX');
    expect(fixture.componentInstance.downloading()).toBe('');
  });

  it('shows generation, publication and their controlled failure causes', () => {
    const fixture = setup([{ ...saved, status: 'PROCESSING', attempts: [{ ...attempt, stage: 'GENERATING', processed: 1 }] }]);
    expect(fixture.nativeElement.textContent).toContain('Gerando a planilha completa');
    fixture.componentInstance.batches.set([{ ...saved, status: 'PROCESSING', attempts: [{ ...attempt, stage: 'PUBLISHING' }] }]);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Confirmando a publicação da planilha');
    for (const cause of ['XLSX_GENERATION_FAILED', 'XLSX_PUBLICATION_FAILED']) {
      fixture.componentInstance.batches.set([{ ...saved, status: 'FAILED', attempts: [{ ...attempt, status: 'FAILED', stage: 'PUBLISHING', cause }] }]);
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('Nenhum download foi publicado');
      expect(fixture.nativeElement.textContent).not.toContain('Baixar planilha XLSX');
    }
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

  function retryable(): ReceiptBatch {
    return { ...saved, status: 'FAILED', attempts: [{ ...attempt, status: 'FAILED', action: 'REPROCESS',
      cause: 'XLSX_PUBLICATION_FAILED', finishedAt: '2026-12-05T12:00:02Z' }] };
  }

  it('binds one reprocess request to the failed attempt and polls its queued batch', () => {
    vi.useFakeTimers();
    try {
      const failed = retryable();
      const fixture = setup([failed]);
      const component = fixture.componentInstance;
      expect(fixture.nativeElement.textContent).toContain('Reprocessar');
      component.reprocess(failed);
      component.reprocess(failed);
      const request = http.expectOne('/api/receipt-batches/synthetic-batch/reprocess');
      expect(request.request.body).toEqual({ attemptId: attempt.id });
      expect(request.request.headers.get('X-Receipt-Reprocess')).toBe('1');
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('Solicitando reprocessamento');
      request.flush({ ...failed, status: 'WAITING' });
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('Aguardando nova leitura de todos os arquivos');
      vi.advanceTimersByTime(2000);
      http.expectOne('/api/receipt-batches').flush({ batches: [{ ...failed, status: 'PROCESSING',
        attempts: [...failed.attempts, { ...attempt, id: 'new-attempt' }] }], timeZone: 'America/Sao_Paulo' });
      expect(component.batches()[0].attempts).toHaveLength(2);
      fixture.destroy();
    } finally { vi.useRealTimers(); }
  });

  it('offers reprocessing only for the current technical failure or interruption with originals', () => {
    const failed = retryable();
    const fixture = setup([failed]);
    const component = fixture.componentInstance;
    for (const batch of [{ ...failed, originalsAvailable: false }, { ...failed, status: 'WAITING' as const },
      { ...failed, status: 'PROCESSING' as const }, completed(),
      { ...failed, attempts: [{ ...failed.attempts[0], action: 'NEW_UPLOAD' as const }] }]) {
      component.batches.set([batch]);
      fixture.detectChanges();
      expect(component.canReprocess(batch)).toBe(false);
      expect(Array.from(fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>)
        .some((button) => button.textContent?.trim() === 'Reprocessar')).toBe(false);
      component.reprocess(batch);
    }
    http.expectNone((request) => request.method === 'POST');
    expect(component.canReprocess({ ...failed, status: 'INTERRUPTED',
      attempts: [{ ...failed.attempts[0], status: 'INTERRUPTED' }] })).toBe(true);
  });

  it('requires refresh after an uncertain reprocess response and preserves that requirement against old queries', () => {
    vi.useFakeTimers();
    try {
      const failed = retryable();
      const fixture = setup([failed, saved]);
      const component = fixture.componentInstance;
      vi.advanceTimersByTime(2000);
      const older = http.expectOne('/api/receipt-batches');
      component.reprocess(failed);
      http.expectOne('/api/receipt-batches/synthetic-batch/reprocess').flush(null, { status: 503, statusText: 'Unavailable' });
      older.flush({ batches: [failed], timeZone: 'America/Sao_Paulo' });
      expect(component.mustRefresh()).toBe(true);
      component.reprocess(failed);
      http.expectNone((request) => request.method === 'POST');
      component.load();
      http.expectOne('/api/receipt-batches').flush({ batches: [completed()], timeZone: 'America/Sao_Paulo' });
      expect(component.mustRefresh()).toBe(false);
      expect(component.reprocessError()).toBeNull();
      expect(component.batches()[0].status).toBe('COMPLETED');
      fixture.destroy();
    } finally { vi.useRealTimers(); }
  });

  it('preserves the accepted reprocess response when an old poll arrives later', () => {
    vi.useFakeTimers();
    try {
      const failed = retryable();
      const fixture = setup([failed, saved]);
      vi.advanceTimersByTime(2000);
      const older = http.expectOne('/api/receipt-batches');
      fixture.componentInstance.reprocess(failed);
      http.expectOne('/api/receipt-batches/synthetic-batch/reprocess').flush({ ...failed, status: 'WAITING' });
      older.flush({ batches: [failed], timeZone: 'America/Sao_Paulo' });
      expect(fixture.componentInstance.batches()[0].status).toBe('WAITING');
      fixture.destroy();
    } finally { vi.useRealTimers(); }
  });

  it('shows server rejection when originals expire after listing and requests fresh availability', () => {
    const failed = retryable();
    const fixture = setup([failed]);
    fixture.componentInstance.reprocess(failed);
    http.expectOne('/api/receipt-batches/synthetic-batch/reprocess').flush({ message: 'Originais expirados. Envie novamente.' },
      { status: 410, statusText: 'Gone' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Originais expirados. Envie novamente.');
    expect(fixture.componentInstance.mustRefresh()).toBe(true);
    expect(fixture.componentInstance.reprocessing()).toBe('');
  });

  it('reports an already completed batch when another request finished before this response', () => {
    const failed = retryable();
    const fixture = setup([failed]);
    fixture.componentInstance.reprocess(failed);
    http.expectOne('/api/receipt-batches/synthetic-batch/reprocess').flush(completed());
    fixture.detectChanges();
    expect(fixture.componentInstance.notice()).toContain('já está concluído');
    expect(fixture.nativeElement.textContent).toContain('Baixar planilha XLSX');
    expect(fixture.componentInstance.canReprocess(fixture.componentInstance.batches()[0])).toBe(false);
  });

  it('keeps failure history without showing obsolete recovery instructions on a completed batch', () => {
    const batch = completed();
    batch.attempts = [...retryable().attempts, { ...batch.attempts[0], id: 'completed-attempt' }];
    const fixture = setup([batch]);
    expect(fixture.nativeElement.textContent).toContain('Tentativa 1 · Falhou');
    expect(fixture.nativeElement.textContent).toContain('Tentativa 2 · Concluído');
    expect(fixture.nativeElement.textContent).toContain('Baixar planilha XLSX');
    expect(fixture.nativeElement.textContent).not.toContain('com os comprovantes corrigidos e legíveis');
    expect(fixture.nativeElement.textContent).not.toContain('Envie os arquivos novamente.');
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

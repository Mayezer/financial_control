import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { interval, timeout } from 'rxjs';
import { ReceiptBatch, ReceiptService } from './receipt.service';

@Component({
  selector: 'app-receipts',
  templateUrl: './receipts.html',
})
export class Receipts {
  private readonly service = inject(ReceiptService);
  private readonly destroyRef = inject(DestroyRef);
  readonly files = signal<File[]>([]);
  readonly batches = signal<ReceiptBatch[]>([]);
  readonly loading = signal(false);
  readonly saving = signal(false);
  readonly loadError = signal(false);
  readonly mustRefresh = signal(false);
  readonly error = signal('');
  readonly notice = signal('');
  readonly downloading = signal('');
  readonly reprocessing = signal('');
  readonly reprocessError = signal<{ batchId: string; message: string } | null>(null);
  readonly downloadError = signal<{ batchId: string; message: string } | null>(null);
  private timeZone = 'America/Sao_Paulo';
  private fetching = false;
  private revision = 0;

  constructor() {
    this.load();
    interval(2000).pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
      if (!this.loadError() && this.batches().some((batch) => batch.status === 'PROCESSING'
        || (batch.status === 'WAITING' && ((batch.originalsAvailable
          && (!batch.attempts.length || batch.attempts.at(-1)?.action === 'REPROCESS'))
          || batch.attempts.some((attempt) => attempt.status === 'VALIDATED'))))) this.load(true);
    });
  }

  load(background = false): void {
    if (this.saving() || this.reprocessing() || this.fetching) return;
    this.fetching = true;
    const revision = this.revision;
    if (!background) this.loading.set(true);
    this.loadError.set(false);
    this.service.list().pipe(timeout(10000), takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (result) => {
        if (revision === this.revision) {
          this.batches.set(result.batches);
          this.timeZone = result.timeZone;
          this.mustRefresh.set(false);
          this.reprocessError.set(null);
        }
        this.fetching = false;
        this.loading.set(false);
      },
      error: () => {
        this.fetching = false;
        this.loading.set(false);
        if (revision === this.revision) this.loadError.set(true);
      },
    });
  }

  select(input: HTMLInputElement): void {
    this.files.set(Array.from(input.files ?? []));
    this.error.set('');
    this.notice.set('');
  }

  upload(event: Event, input: HTMLInputElement): void {
    event.preventDefault();
    if (this.saving() || this.reprocessing() || this.loading() || this.loadError() || this.mustRefresh()) return;
    this.error.set('');
    this.notice.set('');
    const files = this.files();
    if (files.length < 1 || files.length > 10) {
      this.error.set('Selecione de 1 a 10 arquivos por lote.'); return;
    }
    for (let i = 0; i < files.length; i++) {
      if (!/\.(pdf|jpe?g|png)$/i.test(files[i].name)) {
        this.error.set(`Arquivo ${i + 1}: envie PDF, JPG/JPEG ou PNG.`); return;
      }
      if (files[i].size < 1 || files[i].size > 10 * 1024 * 1024) {
        this.error.set(`Arquivo ${i + 1}: o tamanho deve ser de 1 byte a 10 MiB.`); return;
      }
    }
    if (files.reduce((sum, file) => sum + file.size, 0) > 50 * 1024 * 1024) {
      this.error.set('O lote deve ter no máximo 50 MiB.'); return;
    }
    this.saving.set(true);
    this.revision++;
    this.service.upload(files).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (batch) => {
        this.batches.update((batches) => [batch, ...batches].slice(0, 50));
        this.files.set([]);
        input.value = '';
        this.saving.set(false);
        this.notice.set('Envio confirmado. Todos os originais do lote foram guardados.');
      },
      error: (error: HttpErrorResponse) => {
        this.saving.set(false);
        if (error.status === 400 || error.status === 413) {
          const position = error.error?.filePosition;
          const message = typeof error.error?.message === 'string' ? error.error.message : 'Envio inválido ou acima dos limites. Confira os arquivos.';
          this.error.set((position ? `Arquivo ${position}: ` : '') + message);
        } else {
          this.mustRefresh.set(true);
          this.error.set('Não foi possível confirmar o envio. Atualize a lista e confira se o lote foi recebido antes de enviar novamente.');
        }
      },
    });
  }

  date(value: string): string {
    return new Intl.DateTimeFormat('pt-BR', { timeZone: this.timeZone, dateStyle: 'short', timeStyle: 'short' }).format(new Date(value));
  }

  canReprocess(batch: ReceiptBatch): boolean {
    const latest = batch.attempts.at(-1);
    return (batch.status === 'FAILED' || batch.status === 'INTERRUPTED') && batch.originalsAvailable
      && latest?.action === 'REPROCESS' && (latest.status === 'FAILED' || latest.status === 'INTERRUPTED');
  }

  reprocess(batch: ReceiptBatch): void {
    if (!this.canReprocess(batch) || this.reprocessing() || this.saving() || this.loading() || this.loadError() || this.mustRefresh()) return;
    this.reprocessing.set(batch.id);
    this.reprocessError.set(null);
    this.notice.set('');
    this.revision++;
    this.service.reprocess(batch.id, batch.attempts.at(-1)!.id)
      .pipe(timeout(15000), takeUntilDestroyed(this.destroyRef)).subscribe({
        next: (updated) => {
          this.batches.update((batches) => batches.map((item) => item.id === updated.id ? updated : item));
          this.reprocessing.set('');
          this.notice.set(updated.status === 'COMPLETED' ? 'O lote já está concluído. Use a planilha disponível.'
            : updated.status === 'WAITING' || updated.status === 'PROCESSING'
              ? 'Solicitação confirmada. Acompanhe a nova leitura de todos os arquivos na lista.'
              : 'A solicitação anterior já foi processada. Confira a tentativa mais recente antes de reprocessar.');
        },
        error: (error: HttpErrorResponse) => {
          this.reprocessing.set('');
          this.mustRefresh.set(true);
          const message = (error.status === 409 || error.status === 410) && typeof error.error?.message === 'string'
            ? error.error.message : 'Não foi possível confirmar o reprocessamento. Atualize a lista antes de tentar novamente.';
          this.reprocessError.set({ batchId: batch.id, message });
        },
      });
  }

  download(batch: ReceiptBatch): void {
    if (this.downloading() || batch.status !== 'COMPLETED' || !batch.spreadsheet?.available) return;
    this.downloading.set(batch.id);
    this.downloadError.set(null);
    this.service.download(batch.id).pipe(timeout(15000), takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (blob) => {
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `comprovantes-${batch.id}.xlsx`;
        link.click();
        URL.revokeObjectURL(url);
        this.downloading.set('');
      },
      error: (error: HttpErrorResponse) => {
        this.downloading.set('');
        const message = error.status === 410 ? 'Planilha expirada. Envie um novo lote para gerar outra.'
          : error.status === 409 ? 'A planilha ainda não está disponível. Atualize a lista.'
            : 'Não foi possível baixar a planilha. Confira os serviços locais e tente novamente.';
        this.downloadError.set({ batchId: batch.id, message });
        if (error.status === 410 || error.status === 409) {
          this.batches.update((batches) => batches.map((item) => item.id === batch.id && item.spreadsheet
            ? { ...item, spreadsheet: { ...item.spreadsheet, available: false } } : item));
          this.load();
        }
      },
    });
  }

  size(bytes: number): string {
    return (bytes / 1024 / 1024).toLocaleString('pt-BR', { maximumFractionDigits: 2 }) + ' MiB';
  }

  status(value: ReceiptBatch['status']): string {
    return { WAITING: 'Aguardando', PROCESSING: 'Em processamento', COMPLETED: 'Concluído', FAILED: 'Falhou', INTERRUPTED: 'Interrompido' }[value];
  }

  filename(batch: ReceiptBatch, id: string | null): string {
    return batch.files.find((file) => file.id === id)?.filename ?? 'Lote';
  }

  cause(value: string | null): string {
    if (value === 'ATTEMPT_TIMEOUT') return 'O processamento excedeu o prazo de dez minutos.';
    if (value === 'PROCESS_STOPPED') return 'O processamento foi interrompido antes da confirmação.';
    if (value === 'XLSX_GENERATION_FAILED') return 'Não foi possível gerar a planilha completa. Nenhum download foi publicado.';
    if (value === 'XLSX_PUBLICATION_FAILED') return 'Não foi possível confirmar a gravação da planilha. Nenhum download foi publicado.';
    return 'Não foi possível concluir o processamento do lote.';
  }
}

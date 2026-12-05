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
  private timeZone = 'America/Sao_Paulo';
  private fetching = false;
  private revision = 0;

  constructor() {
    this.load();
    interval(2000).pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
      if (!this.loadError() && this.batches().some((batch) => batch.status === 'PROCESSING'
        || (batch.status === 'WAITING' && !batch.attempts.length && batch.originalsAvailable))) this.load(true);
    });
  }

  load(background = false): void {
    if (this.saving() || this.fetching) return;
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
    if (this.saving() || this.loading() || this.loadError() || this.mustRefresh()) return;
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
    return 'Não foi possível concluir o processamento do lote.';
  }
}

import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, ElementRef, OnInit, afterNextRender, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { forkJoin, timeout } from 'rxjs';
import { Category, CategoryService } from '../categories/category.service';
import { CalendarContext, ListedTransaction, TransactionInput, TransactionService } from './transaction.service';
import { formatAmount, parseAmount, validMovementDate } from './transaction-values';

type Field = keyof TransactionInput;
type Form = Record<Field, string>;

@Component({
  selector: 'app-transaction-editor',
  templateUrl: './transaction-editor.html',
})
export class TransactionEditor implements OnInit {
  readonly transaction = input.required<ListedTransaction>();
  readonly mode = input.required<'edit' | 'delete'>();
  readonly completed = output<void>();
  readonly cancelled = output<void>();
  private readonly service = inject(TransactionService);
  private readonly categoryService = inject(CategoryService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly element: ElementRef<HTMLElement> = inject(ElementRef);
  readonly form = signal<Form>({ type: '', amount: '', categoryId: '', movementDate: '', description: '' });
  readonly errors = signal<Partial<Form>>({});
  readonly categories = signal<Category[]>([]);
  readonly context = signal<CalendarContext | null>(null);
  readonly loading = signal(false);
  readonly loadError = signal(false);
  readonly saving = signal(false);
  readonly saveError = signal('');
  readonly formatAmount = formatAmount;

  constructor() {
    afterNextRender(() => this.element.nativeElement.querySelector<HTMLElement>('h3')?.focus());
  }

  ngOnInit(): void {
    const transaction = this.transaction();
    this.form.set({ type: transaction.type, amount: transaction.amount.replace('.', ','),
      categoryId: String(transaction.categoryId), movementDate: transaction.movementDate, description: transaction.description });
    if (this.mode() === 'edit') this.load();
  }

  load(): void {
    if (this.loading() || this.saving()) return;
    this.loading.set(true);
    this.loadError.set(false);
    forkJoin({ categories: this.categoryService.list(), context: this.service.context() })
      .pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
        next: ({ categories, context }) => {
          this.categories.set(categories); this.context.set(context); this.loading.set(false);
        },
        error: () => { this.loadError.set(true); this.loading.set(false); },
      });
  }

  change(field: Field, value: string): void {
    if (this.saving()) return;
    this.form.update((form) => ({ ...form, [field]: value }));
    this.errors.update((errors) => ({ ...errors, [field]: '' }));
  }

  save(event: Event): void {
    event.preventDefault();
    if (this.saving() || this.loading() || this.loadError()) return;
    const form = this.form();
    const amount = parseAmount(form.amount);
    const errors: Partial<Form> = {};
    if (!['INCOME', 'EXPENSE'].includes(form.type)) errors.type = 'Selecione Entrada ou Saída.';
    if (amount === null) errors.amount = 'Informe um valor maior que zero, com até duas casas decimais.';
    if (!this.categories().some((category) => String(category.id) === form.categoryId)) errors.categoryId = 'Selecione uma categoria existente.';
    if (!validMovementDate(form.movementDate)) errors.movementDate = 'Informe uma data válida.';
    this.errors.set(errors);
    if (Object.keys(errors).length) return;
    this.saving.set(true);
    this.saveError.set('');
    this.service.context().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (context) => {
        this.context.set(context);
        if (form.movementDate > context.today) {
          this.errors.set({ movementDate: 'A data não pode estar no futuro.' });
          this.saving.set(false);
          return;
        }
        this.service.update(this.transaction().id, { ...form, amount: amount!, categoryId: Number(form.categoryId) })
          .pipe(timeout(15000), takeUntilDestroyed(this.destroyRef)).subscribe({
            next: () => { this.saving.set(false); this.completed.emit(); },
            error: (error: HttpErrorResponse) => this.failed(error),
          });
      },
      error: () => {
        this.saving.set(false);
        this.saveError.set('Não foi possível verificar a data atual. Seus campos foram mantidos. Tente novamente.');
      },
    });
  }

  delete(): void {
    if (this.saving()) return;
    this.saving.set(true);
    this.saveError.set('');
    this.service.delete(this.transaction().id).pipe(timeout(15000), takeUntilDestroyed(this.destroyRef)).subscribe({
      next: () => { this.saving.set(false); this.completed.emit(); },
      error: (error: HttpErrorResponse) => this.failed(error),
    });
  }

  private failed(error: HttpErrorResponse): void {
    this.saving.set(false);
    if (error.status === 400 && error.error?.fields && Object.keys(error.error.fields).length) {
      this.errors.set(error.error.fields);
    } else {
      this.saveError.set(error.status === 404 ? 'Este lançamento não existe mais. Cancele e atualize o extrato.'
        : 'Não foi possível confirmar a alteração. Seus campos foram mantidos. Se a resposta foi perdida, cancele e atualize o extrato para conferir o resultado antes de tentar novamente.');
    }
  }
}

import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

export interface ReceiptOriginal {
  id: string;
  position: number;
  filename: string;
  mediaType: string;
  sizeBytes: number;
  sha256: string;
  pageCount: number;
  stored: boolean;
}

export interface ReceiptBatch {
  id: string;
  status: 'WAITING' | 'PROCESSING' | 'COMPLETED' | 'FAILED' | 'INTERRUPTED';
  totalBytes: number;
  uploadConfirmedAt: string;
  originalsExpireAt: string;
  originalsAvailable: boolean;
  files: ReceiptOriginal[];
  attempts: ReceiptAttempt[];
}

export interface ReceiptAttempt {
  id: string;
  status: 'PROCESSING' | 'VALIDATED' | 'FAILED' | 'INTERRUPTED';
  stage: 'READING_VALIDATING' | 'AWAITING_PUBLICATION';
  startedAt: string;
  finishedAt: string | null;
  originalId: string | null;
  cause: string | null;
  action: 'NONE' | 'NEW_UPLOAD' | 'REPROCESS';
  processed: number;
  issues: { originalId: string; field: string; code: string; failureType: string; message: string }[];
}

@Injectable({ providedIn: 'root' })
export class ReceiptService {
  private readonly http = inject(HttpClient);

  list() {
    return this.http.get<{ batches: ReceiptBatch[]; timeZone: string }>('/api/receipt-batches');
  }

  upload(files: File[]) {
    const body = new FormData();
    files.forEach((file) => body.append('files', file, file.name));
    return this.http.post<ReceiptBatch>('/api/receipt-batches', body, { headers: { 'X-Receipt-Upload': '1' } });
  }
}

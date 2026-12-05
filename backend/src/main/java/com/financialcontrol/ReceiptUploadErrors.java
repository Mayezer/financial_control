package com.financialcontrol;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.multipart.MultipartException;

@RestControllerAdvice
public class ReceiptUploadErrors {
    @ExceptionHandler(MultipartException.class)
    public ResponseEntity<ReceiptBatchController.UploadError> invalidMultipart() {
        return ResponseEntity.badRequest().body(new ReceiptBatchController.UploadError(
                "Envio incompleto ou acima dos limites. Envie de 1 a 10 arquivos, até 10 MiB por arquivo e 50 MiB no lote.", null));
    }
}

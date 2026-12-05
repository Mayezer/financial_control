package com.financialcontrol;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

record ReceiptFieldCandidates(List<String> emissionDates, List<String> amounts, List<String> issuerNames) {
    private static final Pattern LABEL = Pattern.compile(
            "^(?<label>(?:data (?:de )?)?emiss[aã]o|(?:valor )?total(?: pago| final)?|"
            + "emissor|estabelecimento|nome do emissor|raz[aã]o social)(?:\\s*:\\s*|\\s+|$)(?<value>.*)$",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    ReceiptFieldCandidates {
        emissionDates = List.copyOf(emissionDates);
        amounts = List.copyOf(amounts);
        issuerNames = List.copyOf(issuerNames);
    }

    static ReceiptFieldCandidates locate(String text) {
        var dates = new ArrayList<String>();
        var amounts = new ArrayList<String>();
        var issuers = new ArrayList<String>();
        var lines = text.lines().map(line -> line.replaceAll("[\\h]+", " ").strip()).toList();
        for (int index = 0; index < lines.size(); index++) {
            var match = LABEL.matcher(lines.get(index));
            if (!match.matches()) continue;
            String label = match.group("label");
            String value = match.group("value").strip();
            // Um valor em linha própria só pertence ao rótulo imediatamente anterior.
            if (value.isEmpty() && index + 1 < lines.size()) {
                String next = lines.get(index + 1);
                if (!next.contains(":") && !LABEL.matcher(next).matches()) value = next;
            }
            if (label.matches("(?iu).*(?:emiss[aã]o)")) dates.add(value);
            else if (label.matches("(?iu).*(?:total).*")) amounts.add(value);
            else issuers.add(value);
        }
        return new ReceiptFieldCandidates(dates, amounts, issuers);
    }
}

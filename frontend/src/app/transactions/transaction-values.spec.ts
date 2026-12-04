import { formatAmount, parseAmount, validMovementDate } from './transaction-values';

describe('Exact transaction values', () => {
  it.each([
    ['1000,00', '1000.00'], ['80', '80.00'], ['0,1', '0.10'], ['0.20', '0.20'],
    [' 00080,01 ', '80.01'], ['9007199254740993,01', '9007199254740993.01'],
  ])('converts %s to an exact decimal string', (value, expected) => {
    expect(parseAmount(value)).toBe(expected);
  });

  it.each(['', '0', '0,00', '-80', 'abc', '1,001', '1.000', '1.000,00', '1e3', 'Infinity', 'NaN', '1,2.3'])
  ('rejects invalid monetary input %j without rounding', (value) => expect(parseAmount(value)).toBeNull());

  it('formats large amounts without converting money to a floating point number', () => {
    expect(formatAmount('9007199254740993.01')).toBe('R$ 9.007.199.254.740.993,01');
  });

  it.each(['2026-02-31', '2026-02-29', '2026-13-01', '0000-01-01', '31/02/2026', ''])
  ('rejects invalid calendar date %j', (value) => expect(validMovementDate(value)).toBe(false));

  it.each(['2024-02-29', '2026-12-04', '0001-01-01'])
  ('accepts existing calendar date %s', (value) => expect(validMovementDate(value)).toBe(true));
});

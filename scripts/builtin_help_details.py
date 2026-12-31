"""What Studio's help says about the built-in mapping functions: possible results, inputs and more cases.

As in xpath_help_details.py, a case is an explanation and its inputs. The generator calculates the result.
"""
N = None
AT = '2026-01-15T11:42:18Z'
PEOPLE = [{'name': 'Ada', 'age': 36}, {'name': 'Bo', 'age': None}, {'name': 'Cy', 'age': 20}]
ORDERS = [{'id': 1, 'qty': 0}, {'id': 2, 'qty': 5}, {'id': 3}]
INVALID_DATE = ('Text that is not a date is an error.', 'soon')
NULL_DATE = ('A missing value is an error. Use default() before it.', N)

BUILTINS = {
    # Text
    'concat': ('One text with all values joined in order. Missing values count as empty text.', [
        ('Numbers become text.', 'Total: ', 12.5), ('A missing value adds nothing.', 'A', N, 'B'), ('true becomes a word.', 'Paid: ', True)]),
    'trim': ('Text without spaces, tabs and line breaks at both ends. Empty text for a missing value.', [
        ('Spaces inside stay.', '  a  b '), ('Only spaces.', '   '), ('A missing value gives empty text.', N)]),
    'normalizeSpace': ('Text without spaces at both ends and with single spaces inside. Empty text for a missing value.', [
        ('Tabs and line breaks become one space.', 'a\t\nb'), ('Only spaces.', '   '), ('A missing value gives empty text.', N)]),
    'upperCase': ('The text in capital letters. Empty text for a missing value.', [('Digits and signs stay the same.', 'ord-12b'), ('A missing value gives empty text.', N)]),
    'lowerCase': ('The text in small letters. Empty text for a missing value.', [('Digits and signs stay the same.', 'ORD-12B'), ('A missing value gives empty text.', N)]),
    'capitalize': ('The text with one capital at the start and small letters after it.', [
        ('Only the first word gets a capital. Use titleCase for every word.', 'hELLO wORLD'), ('Empty text.', '')]),
    'stringLength': ('A whole number, 0 or more. 0 for empty text and for a missing value.', [('Spaces count too.', ' a b '), ('Empty text.', ''), ('A missing value.', N), ('A number is counted as text.', 1250)]),
    'substring': ('A part of the text. Empty text when the start is after the end. Positions start at 1.', [
        ('Without a length you get the rest.', 'ORD-123', 5), ('A start after the end.', 'Mina', 9), ('A length that is too long is no problem.', 'Mina', 3, 99),
        ('Position 0 is before the first character and uses up one of the length.', 'Mina', 0, 3)]),
    'substringBefore': ('The text before the first match. Empty text when the token is not there.', [
        ('Only the first match counts.', 'a-b-c', '-'), ('The token is not there, so the result is empty text, not the whole text.', 'Order', '-')]),
    'substringAfter': ('The text after the first match. Empty text when the token is not there.', [
        ('Only the first match counts.', 'a-b-c', '-'), ('The token is not there, so the result is empty text.', 'Order', '-')]),
    'replace': ('The text with every match replaced. The text is unchanged when nothing matches.', [
        ('Every match is replaced.', 'a-b-c', '-', '/'), ('Nothing matches.', 'abc', 'x', 'y'), ('An empty replacement removes the match.', 'A 1 B 2', '[0-9 ]', ''),
        ('A dot means any character. Write \\. for a real dot.', '1.5', '\\.', ','), ('A pattern with a mistake is an error.', 'abc', '[', 'x')]),
    'matches': ('true when any part of the text fits the pattern, otherwise false. Use ^ and $ to test the whole text.', [
        ('Small letters do not fit.', 'Mina', '^[A-Z]+$'), ('Without ^ and $, a part is enough.', 'my ORD-1', 'ORD-[0-9]'), ('A missing value counts as empty text.', N, '^$')]),
    'startsWith': ('true when the text begins with the prefix, otherwise false.', [('Another beginning.', 'INV-42', 'PRE'), ('Upper and lower case are different.', 'pre-42', 'PRE'), ('Every text starts with empty text.', 'PRE', '')]),
    'endsWith': ('true when the text ends with the suffix, otherwise false.', [('Another ending.', '42-X', 'END'), ('Upper and lower case are different.', '42-end', 'END'), ('Every text ends with empty text.', 'END', '')]),
    'contains': ('true when the token occurs anywhere in the text, otherwise false.', [('The token is not there.', 'Order-42', '43'), ('Upper and lower case are different.', 'Order', 'ORDER'), ('Every text contains empty text.', 'Order', '')]),
    'compare': ('-1 when the value sorts before the other text, 0 when both are the same, 1 when it sorts after. Capital letters sort before small letters.', [
        ('The same text gives 0.', 'Ada', 'Ada'), ('The value sorts after the other text.', 'Grace', 'Ada'), ('Upper and lower case are different.', 'a', 'A'),
        ('Values are compared as text: "1" sorts before "9". Use greaterThan for numbers.', 10, 9), ('A missing value counts as empty text.', N, ''), ('A missing value sorts first.', N, 'A')]),
    'translate': ('The text with single characters replaced by position. A character without a partner is removed.', [
        ('No replacement removes the character.', '(12) 34', '() ', ''), ('Characters that are not listed stay the same.', 'abc', 'xyz', '123')]),
    'padLeft': ('Text with at least the requested width. Longer text is not cut.', [('Longer text stays the same.', '123456', 5, '0'), ('Without a fill, spaces are used.', '42', 5), ('A missing value becomes only fill characters.', N, 3, '0')]),
    'padRight': ('Text with at least the requested width. Longer text is not cut.', [('Longer text stays the same.', '123456', 5, '.'), ('Without a fill, spaces are used.', '42', 5)]),
    'tokenize': ('A list with the parts of the text.', [('Two separators in a row give an empty part.', 'a,,b', ','), ('The separator is not there, so the list has one value.', 'abc', ','), ('Empty text.', '', ','), ('One or more spaces.', 'a   b c', '\\s+')]),
    'split': ('A list with the parts of the text.', [('Two separators in a row give an empty part.', 'a,,b', ','), ('The separator is not there, so the list has one value.', 'abc', ','), ('Empty text.', '', ','), ('A dot means any character. Write \\. for a real dot.', '1.2.3', '\\.')]),
    'regexExtract': ('The matching text, or null when nothing matches.', [('Without a group you get the whole match.', 'Order PO-12345 shipped', 'PO-(\\d+)'), ('Nothing matches.', 'Order 7', 'PO-(\\d+)', 1), ('Only the first match counts.', 'a1b22', '\\d+')]),
    'regexExtractAll': ('A list with every match. An empty list when nothing matches.', [('One part of each match.', 'k1=v1;k2=v2', '(\\w+)=(\\w+)', 2), ('Nothing matches.', 'abc', '\\d+')]),
    'titleCase': ('The text with a capital at the start of each word. null for a missing value.', [('An apostrophe stays inside a word.', "ada o'neil"), ('A missing value.', N)]),
    'camelCase': ('One word that starts with a small letter, with a capital for each next word.', [('Dashes and spaces separate words.', 'Order line-item'), ('Already in this form.', 'orderLine')]),
    'snakeCase': ('Small letters with _ between words.', [('A group of capitals stays one word.', 'XMLParser'), ('Spaces separate words.', 'Order Line')]),
    'kebabCase': ('Small letters with - between words.', [('_ separates words too.', 'order_line'), ('Spaces separate words.', 'Order Line')]),
    'splitTrim': ('A list with the parts, without spaces around them. An empty list for a missing value.', [('Keep empty parts.', 'a,,b', ',', True), ('Another separator.', 'a; b', ';'), ('A missing value.', N, ',')]),
    'stripAccents': ('Text without accents. Other characters stay the same.', [('Plain text stays the same.', 'MINA 42'), ('Special letters are written out.', 'Ærø')]),
    'truncate': ('Text with at most the requested number of characters.', [('Short text stays the same.', 'Hi', 8, '...'), ('Without a suffix the text is only cut.', 'Hello World', 5)]),

    # Date and time
    'currentDate': ('Today in UTC, as yyyy-MM-dd.', []), 'currentTime': ('The time now in UTC, as HH:mm:ss.', []), 'currentDateTime': ('The date and time now in UTC.', []),
    'parseDate': ('A complete date and time such as 2026-01-15T00:00:00+00:00. An error when the text is not a date.', [
        ('Text in your own pattern.', '15/01/2026', 'dd/MM/yyyy'), ('The text is local time in Berlin.', '15.01.2026 09:30', 'dd.MM.yyyy HH:mm', 'Europe/Berlin'),
        ('The text does not fit the pattern.', '2026-01-15', 'dd/MM/yyyy'), ('This day does not exist.', '30/02/2026', 'dd/MM/yyyy')]),
    'formatDate': ('Text in the pattern you give. An error when the value is not a date.', [
        ('Names for the day and month.', '2026-01-15', 'EEE dd MMM yyyy'), ('Fixed text goes between single quotes.', AT, "yyyy-MM-dd'T'HH:mm"),
        ('A timezone changes the time first.', AT, 'yyyy-MM-dd HH:mm XXX', 'Asia/Kolkata'), ('Text that is not a date is an error.', 'soon', 'yyyy')]),
    'formatDateTime': ('Text in the pattern you give. An error when the value is not a date.', [
        ('Twelve-hour time.', AT, 'dd/MM/yyyy hh:mm a'), ('MM is the month, mm is the minutes.', AT, 'MM mm'), ('A timezone changes the time first.', AT, 'yyyy-MM-dd HH:mm XXX', 'America/New_York'),
        ('Text that is not a date is an error.', 'soon', 'yyyy')]),
    'convertTimeZone': ('The same moment, written in the other timezone.', [('In winter Berlin has another offset than in summer.', '2026-01-01T10:00:00Z', 'Europe/Berlin'), ('A fixed offset.', '2026-07-01T10:00:00Z', '+05:30'), ('An unknown timezone is an error.', '2026-07-01T10:00:00Z', 'Mars/Base')]),
    'toEpoch': ('A whole number: seconds or milliseconds since January 1, 1970 in UTC.', [('Milliseconds.', '2026-01-15T00:00:00Z', 'milliseconds'), ('Before 1970 the number is negative.', '1969-12-31T23:59:59Z'), INVALID_DATE]),
    'fromEpoch': ('A date and time in UTC.', [('Milliseconds.', 1768435200123, 'milliseconds'), ('0 is the start of 1970.', 0), ('Text that is not a number is an error.', 'abc')]),
    'addDays': ('A date and time with the days added.', [('A negative number goes back.', '2026-01-01', -1), ('The time stays the same.', AT, 1), ('Text that is not a date is an error.', 'soon', 1)]),
    'addMonths': ('A date and time with the months added. A day that does not exist becomes the last day of the month.', [('A negative number goes back.', '2026-03-31', -1), ('Twelve months are a year.', '2028-02-29', 12), ('Text that is not a date is an error.', 'soon', 1)]),
    'addHours': ('A date and time with the hours added.', [('A negative number goes back, here to the day before.', '2026-01-15T01:00:00Z', -2), ('A date without a time starts at 00:00.', '2026-01-15', 6)]),
    'addMinutes': ('A date and time with the minutes added.', [('A negative number goes back.', AT, -45), ('The day can change.', '2026-01-15T23:50:00Z', 15)]),
    'addSeconds': ('A date and time with the seconds added.', [('A negative number goes back.', AT, -20), ('The day can change.', '2026-01-15T23:59:59Z', 1)]),
    'addBusinessDays': ('A working day. A date gives a date, and a date and time keeps its time.', [('Friday plus one is Monday.', '2026-01-16', 1), ('A negative number goes back.', '2026-01-19', -1), ('The time stays the same.', '2026-01-16T09:00:00Z', 1)]),
    'businessDaysBetween': ('A whole number of working days. Negative when the second date is earlier. 0 for the same day.', [('The same day.', '2026-01-16', '2026-01-16'), ('The second date is earlier.', '2026-01-19', '2026-01-16'), ('A holiday is not counted.', '2026-12-24', '2026-12-28', ['2026-12-25'])]),
    'dateDifference': ('A number of days, which can have decimals. Negative when the second date is earlier. 0 when both are the same.', [('The same moment gives 0.', AT, AT), ('The second date is earlier.', '2026-01-17', '2026-01-15'), ('Twelve hours are half a day.', '2026-01-15T00:00:00Z', '2026-01-15T12:00:00Z')]),
    'isoWeek': ('A whole number from 1 to 53.', [('The first days of January can belong to the last week of the year before.', '2027-01-01'), INVALID_DATE]),
    'dayOfWeek': ('A whole number: 1 is Monday and 7 is Sunday.', [('A Sunday.', '2026-01-18'), ('A Monday.', '2026-01-19'), INVALID_DATE]),
    'lastDayOfMonth': ('A date as yyyy-MM-dd.', [('February in a normal year.', '2026-02-10'), ('A month with 31 days.', '2026-01-31'), INVALID_DATE]),
    'isDate': ('true or false. Never an error.', [('This day does not exist.', '2026-02-30'), ('Not a date.', 'soon'), ('A missing value is not a date.', N), ('The text does not fit the pattern.', '2026-01-15', 'dd.MM.yyyy')]),
    'year': ('A whole number, such as 2026.', [('A date without a time.', '2026-12-31'), INVALID_DATE]),
    'month': ('A whole number from 1 to 12.', [('A date without a time.', '2026-12-31'), INVALID_DATE]),
    'day': ('A whole number from 1 to 31.', [('A date without a time.', '2026-12-31'), INVALID_DATE]),
    'hour': ('A whole number from 0 to 23.', [('A date without a time gives 0.', '2026-12-31'), INVALID_DATE]),
    'minute': ('A whole number from 0 to 59.', [('A date without a time gives 0.', '2026-12-31'), INVALID_DATE]),
    'second': ('A whole number from 0 to 59. Parts of a second are left out.', [('A part of a second.', '2026-12-31T10:00:07.900Z'), INVALID_DATE]),
    'timezoneFromDateTime': ('The offset from UTC, such as +0530.', [('UTC.', AT), ('A date without a timezone is read as UTC.', '2026-01-15')]),

    # Comparison
    'equal': ('true when both values are the same, otherwise false.', [('Different values.', 3, 4), ('Number text is compared as a number with a number.', '3', 3), ('Upper and lower case are different.', 'a', 'A'), ('Two missing values are the same.', N, N), ('A missing value is not empty text.', N, '')]),
    'notEqual': ('true when the values are different, otherwise false.', [('The same value.', 3, 3), ('Number text is compared as a number with a number.', '3', 3), ('Upper and lower case are different.', 'a', 'A')]),
    'greaterThan': ('true when the first value is larger, otherwise false. false when both are the same.', [('The same value gives false.', 3, 3), ('Number text is compared as a number with a number.', '10', 9), ('Two texts are compared by letters: "1" sorts before "9".', '10', '9')]),
    'lessThan': ('true when the first value is smaller, otherwise false. false when both are the same.', [('The same value gives false.', 3, 3), ('Number text is compared as a number with a number.', '10', 9), ('Dates written as yyyy-MM-dd can be compared as text.', '2026-01-15', '2026-02-01')]),
    'greaterOrEqual': ('true when the first value is larger or the same, otherwise false.', [('Smaller.', 3, 4), ('Larger.', 5, 4)]),
    'lessOrEqual': ('true when the first value is smaller or the same, otherwise false.', [('Smaller.', 3, 4), ('Larger.', 5, 4)]),
    'deepEqual': ('true when both values have the same content, otherwise false.', [('The order of fields does not matter.', {'a': 1, 'b': 2}, {'b': 2, 'a': 1}), ('The order in a list matters.', [1, 2], [2, 1]), ('A number and a text are different.', {'id': 7}, {'id': '7'})]),

    # Numbers
    'add': ('A number. Decimals are exact.', [('Decimals stay exact.', 0.1, 0.2), ('Number text is accepted.', '12', 3), ('Text that is not a number is an error.', 'abc', 1), ('A missing value is an error.', N, 1)]),
    'subtract': ('A number. Decimals are exact.', [('Decimals stay exact.', 1.1, 0.9), ('The result can be negative.', 3, 12), ('A missing value is an error.', N, 1)]),
    'multiply': ('A number. Decimals are exact.', [('Decimals stay exact.', 19.99, 3), ('Times 0.', 5, 0), ('A missing value is an error.', N, 1)]),
    'divide': ('A number, with decimals when needed.', [('The result has decimals.', 10, 4), ('A division that never ends is rounded.', 1, 3), ('Dividing by 0 is an error.', 1, 0)]),
    'mod': ('The remainder. It has the sign of the second number.', [('No remainder.', 12, 3), ('A negative value.', -13, 3), ('Dividing by 0 is an error.', 1, 0)]),
    'modulo': ('The remainder. It has the sign of the divisor.', [('No remainder.', 10, 5), ('A negative value.', -13, 5), ('Dividing by 0 is an error.', 1, 0)]),
    'decimalMath': ('Text with exactly the requested number of decimals.', [('Divide and round to two decimals.', '10', 'divide', '3', 2), ('half-even rounds exactly half to the even digit.', '0.125', 'add', '0', 2, 'half-even'), ('truncate only cuts off.', '1.999', 'add', '0', 2, 'truncate'), ('Dividing by 0 is an error.', '1', 'divide', '0', 2)]),
    'number': ('A number. An error when the text is not a number.', [('Text without decimals gives a whole number.', ' 42 '), ('A comma is not accepted. Use parseNumber.', '1,234.50'), ('Text that is not a number is an error.', 'abc'), ('Empty text is an error, not 0.', ''), ('A missing value is an error.', N)]),
    'integer': ('A whole number. Decimals are cut off, not rounded.', [('Decimals are cut off.', 12.9), ('A negative number.', -12.9), ('Text that is not a number is an error.', 'abc')]),
    'round': ('The nearest number with the requested decimals. Exactly half goes up.', [('Without a precision you get a whole number.', 2.5), ('A negative half goes up, toward zero.', -2.5), ('A negative precision rounds to hundreds.', 1250, -2), ('Below half goes down.', 3.4)]),
    'roundHalfToEven': ('The nearest number with the requested decimals. Exactly half goes to the even digit.', [('Half goes to the even number 4.', 3.5), ('Two decimals.', 1.005, 2), ('Not exactly half, so it goes up.', 2.51)]),
    'roundDecimal': ('The rounded number. The mode decides what happens with exactly half.', [('HALF_EVEN goes to the even digit.', 2.665, 2, 'HALF_EVEN'), ('DOWN only cuts off.', 2.679, 2, 'DOWN'), ('UP always goes away from zero.', 2.671, 2, 'UP'), ('A negative scale rounds to hundreds.', 1250, -2), ('Another mode is an error.', 1.5, 0, 'NEAREST')]),
    'floor': ('The next whole number down.', [('A negative number moves away from zero.', -3.2), ('A whole number stays the same.', 4), ('A missing value is an error.', N)]),
    'ceiling': ('The next whole number up.', [('A negative number moves toward zero.', -3.2), ('A whole number stays the same.', 4), ('A missing value is an error.', N)]),
    'abs': ('The number without its minus sign, 0 or more.', [('A positive number stays the same.', 12.5), ('Zero.', 0)]),
    'sqrt': ('A number, 0 or more. An error for a negative number.', [('Not a whole number.', 2), ('A negative number is an error.', -1)]),
    'power': ('A number: the value multiplied by itself as often as the exponent says.', [('Exponent 0 always gives 1.', 7, 0), ('A negative exponent.', 2, -1), ('Exponent 0.5 is the square root.', 81, 0.5)]),
    'clamp': ('The value itself, or the limit it goes past.', [('Inside the range.', 50, 0, 100), ('Below the range.', -5, 0, 100), ('Exactly on the limit.', 100, 0, 100)]),
    'formatNumber': ('Text in the pattern you give.', [('Fixed decimals.', 5, '0.00'), ('Zeros in front.', 42, '000000'), ('A percentage.', 0.256, '0.0%'), ('Brackets for negative amounts.', -1250.5, '#,##0.00;(#,##0.00)')]),
    'parseNumber': ('A number. When the text is not a number: the default, or null without one.', [('Commas between thousands.', '1,234.56'), ('Brackets mean a negative amount.', '(42)'), ('Not a number, without a default.', 'abc'), ('Not a number, with a default.', 'abc', 0), ('Empty text.', '', 0)]),
    'min': ('The lowest number, or null when the list is empty.', [('An empty list.', []), ('A missing value in the list is an error.', [5, N, 3]), ('Decimals.', [2.5, 2.25])]),
    'max': ('The highest number, or null when the list is empty.', [('An empty list.', []), ('A missing value in the list is an error.', [5, N, 3]), ('Negative numbers.', [-5, -2])]),
    'sum': ('The total. 0 when the list is empty.', [('An empty list.', []), ('A missing value in the list is an error. sumBy skips it.', [5, N, 3]), ('Decimals stay exact.', [0.1, 0.2]), ('Text that is not a number is an error.', [1, 'abc'])]),
    'average': ('The average. 0 when the list is empty.', [('An empty list.', []), ('A missing value in the list is an error. averageBy skips it.', [5, N, 3]), ('The result can have decimals.', [1, 2])]),
    'count': ('A whole number, 0 or more. A single object or text counts as one item.', [('An empty list.', []), ('A missing value.', N), ('Missing items count too.', [1, N, 2]), ('One object.', {'id': 1})]),

    # Lookups
    'lookup': ('The value of the key. When the key is not there: the default, or null without one.', [('The key is not there, with a default.', 'XX', {'US': 'United States'}, 'Unknown'), ('The key is not there, without a default.', 'XX', {'US': 'United States'}), ('A number finds the key with the same text.', 7, {'7': 'Seven'})]),
    'lookupTable': ('The value of the key in the table. When the key is not there: the default, or null without one.', [('The key is not there, with a default.', 'XX', 'countries', 'Unknown'), ('The key is not there, without a default.', 'XX', 'countries'), ('Upper and lower case are different.', 'us', 'countries', 'Unknown'), ('A table that does not exist is an error.', 'US', 'cities')]),
    'reverseLookup': ('The key that has this value. When no key has it: the default, or null without one.', [('No key has this value.', 'Peru', 'countries', 'Unknown'), ('Without a default.', 'Peru', 'countries')]),
    'lookupKey': ('Text that joins the parts of a key for a table with more than one key column.', [('Three parts.', 'US', 'USD', 7), ('A missing part is an error.', 'US', N)]),
    'lookupIf': ('The table value when the condition is true. The default (or null) when it is false or the key is not there.', [('The condition is false.', 'CA', 'countries', False, 'Unknown'), ('The key is not there.', 'XX', 'countries', True, 'Unknown')]),
    'requireLookup': ('The value of the key in the table. An error when the key is not there.', [('The key is not there.', 'XX', 'countries')]),

    # Lists and records
    'filterBy': ('A list with the records that match. An empty list when none do.', [('Records that have the field.', ORDERS, 'qty', 'exists'), ('Records without the field.', ORDERS, 'qty', 'missing'), ('Nothing matches.', ORDERS, 'qty', 'gt', 100), ('Another operator is an error.', ORDERS, 'qty', 'above', 1)]),
    'partitionBy': ('An object with two lists: matched and unmatched.', [('An empty list.', [], 'qty', 'gt', 0), ('Records without the field go to matched.', ORDERS, 'qty', 'missing')]),
    'partitionRequired': ('An object with two lists: accepted and rejected.', [('0 and false are not missing.', [{'id': 0, 'ok': False}], ['id', 'ok']), ('Empty text is missing.', [{'id': ''}], ['id'])]),
    'sortBy': ('The same records in order. Records without the field come last.', [('Without an order, low to high.', PEOPLE, 'age'), ('By text.', PEOPLE, 'name', 'desc')]),
    'orderBy': ('The same records in order. Records without the field come last.', [('One field.', PEOPLE, ['age']), ('High to low.', PEOPLE, ['age desc'])]),
    'pluck': ('A list with one value for each record. null when a record does not have the field.', [('One item of a list inside the record.', [{'prices': [{'net': 5}]}], 'prices[1].net'), ('An empty list.', [], 'id')]),
    'pivotRecords': ('A list with one object for each key.', [('Two different keys.', [{'id': 1, 'm': 'net', 'v': 5}, {'id': 2, 'm': 'net', 'v': 7}], ['/id'], '/m', '/v'), ('The same column twice for one key is an error.', [{'id': 1, 'm': 'net', 'v': 5}, {'id': 1, 'm': 'net', 'v': 7}], ['/id'], '/m', '/v')]),
    'unpivotRecords': ('A list with one row for each value.', [('A field that is not there is skipped.', [{'id': 1, 'values': {'net': 20}}], ['/id'], '/values', ['net', 'tax'])]),
    'reconcileRecords': ('An object with four lists: inserted, updated, deleted and unchanged.', [('Nothing changed.', [{'id': 1}], [{'id': 1}], ['/id']), ('A record is gone.', [{'id': 1}], [], ['/id']), ('The same key twice is an error.', [{'id': 1}, {'id': 1}], [], ['/id'])]),
    'aggregateRecords': ('A list with one object for each group.', [('Average and highest.', [{'r': 'W', 'a': 4}, {'r': 'W', 'a': 6}], ['/r'], [{'name': 'avg', 'op': 'average', 'path': '/a'}, {'name': 'top', 'op': 'max', 'path': '/a'}]), ('No records give no groups.', [], ['/r'], [{'name': 'n', 'op': 'count', 'path': '/a'}])]),
    'nestRecords': ('A list with one object for each key, each with its child records.', [('Only the chosen fields go to the child.', [{'id': 1, 'sku': 'X', 'qty': 2}], ['id'], 'lines', ['sku']), ('No records.', [], ['id'], 'lines')]),
    'validateRecords': ('An object with accepted, rejected and errorCount.', [('Everything is correct.', [{'email': 'ada@example.com'}], [{'rule': 'required', 'path': 'email'}]), ('Stop after one error.', [{'a': ''}, {'a': ''}], [{'rule': 'required', 'path': 'a'}], 1)]),
    'joinRecords': ('A list of objects with left and right.', [('left keeps records without a match.', [{'id': 1}, {'id': 2}], [{'id': 1, 't': 'S'}], ['/id'], ['/id'], 'left'), ('anti keeps only records without a match.', [{'id': 1}, {'id': 2}], [{'id': 1}], ['/id'], ['/id'], 'anti')]),
    'joinBy': ('A list of merged records. Records without a match are left out.', [('No match gives an empty list.', [{'id': 1}], [{'id': 2}], 'id', 'id'), ('Every match gives a record.', [{'id': 1}], [{'id': 1, 't': 'A'}, {'id': 1, 't': 'B'}], 'id', 'id')]),
    'deduplicateRecords': ('A list with one record for each key.', [('Keep the last one.', [{'id': 1, 'v': 'old'}, {'id': 1, 'v': 'new'}], ['/id'], 'last'), ('Records without the key are all kept.', [{'v': 1}, {'v': 2}], ['/id'])]),
    'enrich': ('One object with the fields of both. A field in both takes the second value.', [('The second value wins.', {'id': 7, 'status': 'new'}, {'status': 'ready'}), ('A list is an error.', [1], {'a': 1})]),
    'chunks': ('A list of smaller lists. The last one can be shorter.', [('Fewer records than the size.', [1, 2], 5), ('An empty list.', [], 5), ('A size of 0 is an error.', [1], 0)]),
    'indexBy': ('One object with the records by key.', [('The same key twice is an error.', [{'id': 'A'}, {'id': 'A'}], 'id'), ('Keep the last one.', [{'id': 'A', 'v': 1}, {'id': 'A', 'v': 2}], 'id', 'last')]),
    'sumBy': ('The total. 0 when there are no values.', [('An empty list.', [], 'amount'), ('Missing fields are skipped.', [{'amount': 5}, {}], 'amount'), ('Number text is an error. Convert it first.', [{'amount': '5'}], 'amount')]),
    'averageBy': ('The average, or null when there are no values.', [('An empty list.', [], 'amount'), ('Number text is an error. Convert it first.', [{'amount': '5'}], 'amount')]),
    'minBy': ('One record, or null when there are none.', [('An empty list.', [], 'price'), ('The first record wins when values are the same.', [{'id': 1, 'p': 5}, {'id': 2, 'p': 5}], 'p')]),
    'maxBy': ('One record, or null when there are none.', [('An empty list.', [], 'price'), ('The first record wins when values are the same.', [{'id': 1, 'p': 5}, {'id': 2, 'p': 5}], 'p')]),
    'countBy': ('An object with a count for each value.', [('Missing fields are skipped.', [{'s': 'A'}, {}], 's'), ('An empty list.', [], 's')]),
    'group': ('A list of lists. Each inner list has the records with the same value.', [('Without a path, equal values are grouped.', ['A', 'B', 'A']), ('An empty list.', [], 'id')]),
    'top': ('A list with the highest values, high to low.', [('Without a count you get one.', [7, 9, 2]), ('A count larger than the list.', [2, 1], 5)]),
    'distinctValues': ('A list with each value once, in the original order.', [('1 and the text 1 are different.', [1, '1', 1]), ('Objects with the same content.', [{'a': 1, 'b': 2}, {'b': 2, 'a': 1}]), ('An empty list.', [])]),
    'sort': ('The values in order, low to high.', [('High to low.', [3, 1, 2], True), ('Texts: capitals come before small letters.', ['b', 'a', 'C']), ('An empty list.', [])]),
    'reverse': ('The list, or the text, in opposite order.', [('A text is reversed too.', 'MINA'), ('An empty list.', [])]),
    'first': ('The first value, or null when the list is empty.', [('An empty list.', []), ('A single value counts as the first one.', 'Ada')]),
    'last': ('The last value, or null when the list is empty.', [('An empty list.', []), ('A single value counts as the last one.', 'Ada')]),
    'indexOf': ('A whole number starting at 0, or -1 when the item is not there.', [('The first item has position 0.', ['Ada', 'Grace'], 'Ada'), ('The item is not there.', ['Ada', 'Grace'], 'Bo'), ('The position inside a text.', 'Order-42', '-')]),
    'subsequence': ('A part of the list. Positions start at 0 and the end is not included.', [('Without an end you get the rest.', [1, 2, 3], 1), ('A start after the end gives an empty list.', [1, 2], 5), ('An end after the last item is no problem.', [1, 2], 0, 9)]),
    'flatten': ('One list. Only one level is opened.', [('A deeper list stays a list.', [[1, [2]], [3]]), ('Single values stay.', [1, [2]])]),
    'join': ('One text with the values and the separator between them. Empty text for an empty list.', [('An empty list.', [], ','), ('Missing values become empty text.', ['A', N, 'B'], ','), ('Numbers become text.', [1, 2.5], '; ')]),
    'zip': ('A list of pairs. It stops at the end of the shorter list.', [('One list is empty.', [1], []), ('Lists of the same length.', ['a', 'b'], [1, 2])]),

    # Documents
    'flattenObject': ('One object without objects inside it.', [('Another separator.', {'a': {'b': 1}}, '_'), ('Lists stay lists.', {'a': [1, 2]}, '.', 'keep')]),
    'unflattenObject': ('An object with objects and lists inside it.', [('Another separator.', {'a_b': 1}, '_'), ('Two fields that do not fit together are an error.', {'a': 1, 'a.b': 2})]),
    'jsonPointer': ('The value at the path. When it is not there: the default, or an error without one.', [('Lists start at 0 in this path.', {'lines': [{'sku': 'X'}]}, '/lines/0/sku'), ('Not there, with a default.', {'a': 1}, '/b', 'none'), ('Not there, without a default.', {'a': 1}, '/b')]),
    'jsonPatch': ('The changed document. An error when one operation is not possible, and then nothing is changed.', [('Add and remove a field.', {'a': 1}, [{'op': 'add', 'path': '/b', 'value': 2}, {'op': 'remove', 'path': '/a'}]), ('The field to replace is not there.', {'a': 1}, [{'op': 'replace', 'path': '/x', 'value': 2}])]),
    'jsonMergePatch': ('The changed document. null in the patch removes a field.', [('Add a field.', {'a': 1}, {'b': 2}), ('A list is replaced as a whole.', {'a': [1, 2]}, {'a': [3]})]),
    'jsonDiff': ('A list of changes. An empty list when both are the same.', [('No difference.', {'a': 1}, {'a': 1}), ('A field was added and one removed.', {'a': 1}, {'b': 1})]),

    # Conversion
    'string': ('Text. Empty text for a missing value.', [('true becomes a word.', True), ('A missing value.', N), ('A number keeps its decimals.', 12.5)]),
    'boolean': ('true for true, 1, yes and on, in any case. false for everything else.', [('The word no.', 'no'), ('The number 1.', 1), ('An unknown word is false, not an error.', 'maybe'), ('A missing value.', N), ('Upper and lower case do not matter.', 'TRUE')]),
    'jsonParse': ('The value in the JSON text. An error when it is not JSON.', [('A list.', '[1, 2]'), ('Not JSON.', '{id: 7}')]),
    'jsonRender': ('JSON text, for example {"id": 7}.', [('A list.', [1, 'a', True]), ('A missing value.', N), ('Text gets quotes.', 'Ada')]),
    'render-xml': ('XML text with one outer element, for example <person>Ada</person>.', [('@ makes an attribute and #text the content.', {'@id': '7', '#text': 'Ada'}, 'person'), ('A list repeats the element.', {'line': [1, 2]}, 'order'), ('Readable, with line breaks.', {'name': 'Ada'}, 'person', True)]),

    # General
    'coalesce': ('The first value that is not missing and not empty text. null when there is none.', [('0 is a value.', 0, 5), ('Empty text is skipped.', '', N, 'C'), ('Nothing is there.', N, '')]),
    'default': ('The value, or the fallback when it is missing or empty.', [('There is a value.', 'A', 'B'), ('0 is a value.', 0, 5), ('A missing value.', N, 'B')]),
    'exists': ('true when there is a value, otherwise false.', [('A missing value.', N), ('Empty text.', ''), ('0 is a value.', 0), ('false is a value too.', False), ('An empty list.', [])]),
    'empty': ('true when there is no value, otherwise false.', [('A missing value.', N), ('Empty text.', ''), ('0 is a value.', 0), ('A space is a value. Use isBlank to ignore spaces.', ' ')]),
    'isBlank': ('true when there is no value or only spaces, otherwise false.', [('A missing value.', N), ('Text.', 'a'), ('0 is a value.', 0), ('An empty list.', [])]),
    'not': ('true or false, the opposite of the value.', [('false becomes true.', False), ('A missing value counts as false.', N), ('Any text counts as true, also the word false. Use boolean() first to read the word.', 'false')]),
    'ifThenElse': ('The second value when the condition is true, otherwise the third.', [('The condition is false.', False, 'yes', 'no'), ('A missing condition counts as false.', N, 'yes', 'no'), ('Any text counts as true, also the word false. Use boolean() first to read the word.', 'false', 'yes', 'no')]),
    'uuid': ('A new random ID of 36 characters each time.', []),
    'switchCase': ('The result of the first match. When nothing matches: the default, or null without one.', [('Nothing matches, with a default.', 'X', 'A', 'Approved', 'Unknown'), ('Nothing matches, without a default.', 'X', 'A', 'Approved'), ('The number 1 and the text 1 are different.', 1, '1', 'text', 1, 'number')]),
    'nullIf': ('The value itself, or null when it is one of the texts you give.', [('The value is one of them.', 'N/A', 'N/A', ''), ('Upper and lower case are different.', 'n/a', 'N/A')]),

    # Encoding
    'base64Encode': ('Base64 text. Empty text for a missing value.', [('Special letters are encoded as UTF-8.', 'é'), ('Empty text.', '')]),
    'base64Decode': ('The original text. An error when it is not Base64.', [('Empty text.', ''), ('Not Base64.', '@@@')]),
    'hexEncode': ('Hexadecimal text, two characters for each byte.', [('Special letters are encoded as UTF-8.', 'é'), ('Empty text.', '')]),
    'hexDecode': ('The original text. An error when it is not hexadecimal.', [('More characters.', '4d494e41'), ('Not hexadecimal.', 'XYZ')]),
    'urlEncode': ('Text that is safe in a web address.', [('Signs are encoded.', 'a/b?c=1&d'), ('Letters, digits and - _ . ~ stay the same.', 'ORD-12_3.csv')]),
    'urlDecode': ('The original text.', [('A plus sign stays a plus sign.', 'A+B'), ('Nothing to decode.', 'ORD-1')]),
    'hash': ('Hexadecimal text. The same input always gives the same result.', [('Empty text also has a hash.', ''), ('A shorter, older algorithm.', 'abc', 'md5'), ('An unknown algorithm is an error.', 'abc', 'sha9')]),
    'hmac': ('A signature as hexadecimal or Base64 text. The same text and key always give the same result.', [('Base64 output.', 'message', 'secret', 'sha256', 'base64'), ('Another key gives another signature.', 'message', 'other'), ('An unknown algorithm is an error.', 'message', 'secret', 'md4')]),
    'maskText': ('The text with the first characters hidden.', [('Take care: text that is not longer than the visible part is not hidden.', '123', 4, '*'), ('Nothing stays visible.', '12345678', 0), ('Without settings, four characters stay visible.', '4111111111111111')]),
    'redactKeys': ('The same document with the values of these fields replaced.', [('Fields inside lists and objects too, in any case.', {'users': [{'Password': 'x'}]}, ['password']), ('Your own replacement.', {'token': 'x'}, ['token'], '***'), ('The field is not there.', {'a': 1}, ['token'])]),
}

# What each parameter means, by its name in the signature. PARAMETERS_FOR has one function's own wording.
PARAMETERS = {
    'value': 'The value to work on.', '…values': 'More values. You can add as many as you need.', 'token': 'The text to look for, exactly as written.',
    'start': 'The first position.', 'length': 'How many characters to take. Leave it out for the rest.', 'pattern': 'A regular expression, such as [0-9]+ for digits.',
    'replacement': 'The new text.', 'prefix': 'The beginning to look for.', 'suffix': 'The ending to look for.', 'other': 'The second value.',
    'from': 'The characters to replace.', 'to': 'The new characters, in the same positions.', 'width': 'The number of characters the result should have.',
    'fill': 'The character to add. A space when you leave it out.', 'group': 'Which part in brackets to return: a number or a name. 0 is the whole match.',
    'separator': 'The text between the parts.', 'keepEmpty': 'true to keep empty parts.', 'maxLength': 'The most characters the result can have.',
    'timeZone': 'A timezone such as Europe/Berlin, +05:30 or UTC.', 'unit': 'seconds (used when you leave it out) or milliseconds.', 'days': 'How many days. A negative number goes back.',
    'months': 'How many months. A negative number goes back.', 'hours': 'How many hours. A negative number goes back.', 'minutes': 'How many minutes. A negative number goes back.',
    'seconds': 'How many seconds. A negative number goes back.', 'holidays': 'A list of dates that are not working days.', 'precision': 'How many decimals to keep. 0 when you leave it out.',
    'exponent': 'The power to use.', 'divisor': 'The number to divide by. Not 0.', 'minimum': 'The lowest result.', 'maximum': 'The highest result.',
    'scale': 'How many decimals the result has.', 'mode': 'How to handle the special case. See the description.', 'locale': 'A language and country such as en-US or de-DE.',
    'default': 'The result when nothing is found. null when you leave it out.', 'values': 'A list of values.', 'table': 'An object with keys and values.', 'name': 'The name of the lookup table.',
    'condition': 'true or false.', 'record': 'One object.', 'fields': 'An object with the fields to add.', 'records': 'A list of objects.', 'size': 'How many records in each part, from 1 to 10000.',
    'left': 'The first list of records.', 'right': 'The second list of records.', 'leftKey': 'The key field in the first list.', 'rightKey': 'The key field in the second list.',
    'leftKeys': 'Paths of the key fields in the first list, such as /id.', 'rightKeys': 'Paths of the key fields in the second list, such as /id.', 'path': 'The field to use. Use dots for fields inside objects, such as customer.name.',
    'paths': 'A list of the fields that must have a value.', 'duplicates': 'What to do with the same key twice: error, first or last.', 'count': 'How many values. 1 when you leave it out.',
    'descending': 'true for high to low.', 'item': 'The value to find.', 'end': 'The position to stop before.', 'keys': 'The fields that identify a record.',
    'operator': 'eq, ne, gt, gte, lt, lte, exists or missing.', 'order': 'asc (low to high, used when you leave it out) or desc.', 'operation': 'add, subtract, multiply or divide.',
    'rounding': 'half-even, half-up or truncate.', 'columnPath': 'The field with the column name.', 'valuePath': 'The field with the value.', 'valuesPath': 'The object with the values.',
    'columns': 'A list of the fields to turn into rows.', 'before': 'The earlier version.', 'after': 'The later version.', 'metrics': 'A list of calculations, each with name, op and path.',
    'childName': 'The name of the list inside each object.', 'childFields': 'The fields each child keeps. All when you leave it out.', 'rules': 'A list of rules, each with rule and path.',
    'maxErrors': 'Stop after this many errors.', 'arrays': 'index or keep.', 'document': 'The JSON value to work on.', 'pointer': 'A path such as /customer/id.', 'operations': 'A list of changes, each with op and path.',
    'patch': 'An object with the changes.', 'keep': 'first or last.', 'fieldNames': 'A list of field names to hide.', 'text': 'The text to work on.', 'visibleSuffix': 'How many characters stay visible at the end. 4 when you leave it out.',
    'marker': 'The character shown instead. * when you leave it out.', 'algorithm': 'The name of the algorithm. sha256 when you leave it out.', 'key': 'The secret key.', 'output': 'hex (used when you leave it out) or base64.',
    'rootName': 'The name of the outer element.', 'pretty': 'true for line breaks and indents.', '…fallbacks': 'More values, tried in order.', 'fallback': 'The result when there is no value.',
    'trueValue': 'The result when the condition is true.', 'falseValue': 'The result when the condition is false.', 'match': 'The value to compare with.', 'result': 'The result for this match.',
    '…': 'More pairs of a match and a result.', '…sentinels': 'One or more values that mean "no value".', 'first': 'The first part.', 'second': 'The second part.', '...': 'More parts.',
}
PARAMETERS_FOR = {
    ('substring', 'start'): 'The first position, starting at 1.', ('subsequence', 'start'): 'The first position, starting at 0.',
    ('dateDifference', 'from'): 'The first date.', ('dateDifference', 'to'): 'The second date.', ('businessDaysBetween', 'from'): 'The first date. It is not counted.',
    ('businessDaysBetween', 'to'): 'The second date. It is counted.', ('parseDate', 'pattern'): 'How the text is written, such as dd/MM/yyyy.', ('isDate', 'pattern'): 'How the text is written, such as dd/MM/yyyy.',
    ('formatDate', 'pattern'): 'How to write the date, such as dd/MM/yyyy.', ('formatDateTime', 'pattern'): 'How to write the date, such as dd/MM/yyyy HH:mm.',
    ('formatNumber', 'pattern'): 'How to write the number, such as #,##0.00.', ('truncate', 'suffix'): 'Text to show at the end when something is cut off.',
    ('joinRecords', 'mode'): 'inner, left, right, full, semi or anti.', ('roundDecimal', 'mode'): 'HALF_UP, HALF_EVEN, HALF_DOWN, UP, DOWN, CEILING or FLOOR.', ('formatNumber', 'mode'): 'HALF_EVEN, HALF_UP, HALF_DOWN, UP, DOWN, CEILING or FLOOR.',
    ('add', 'other'): 'The number to add.', ('subtract', 'other'): 'The number to take away.', ('multiply', 'other'): 'The number to multiply by.', ('divide', 'other'): 'The number to divide by. Not 0.', ('mod', 'other'): 'The number to divide by. Not 0.',
    ('redactKeys', 'replacement'): 'The text to show instead. [REDACTED] when you leave it out.', ('orderBy', 'keys'): 'A list of fields. Add desc for high to low.', ('sort', 'descending'): 'true for high to low.',
    ('zip', 'other'): 'The second list.', ('decimalMath', 'other'): 'The second number.', ('lookup', 'value'): 'The key to find.', ('lookupTable', 'value'): 'The key to find.', ('requireLookup', 'value'): 'The key to find.', ('lookupIf', 'value'): 'The key to find.', ('reverseLookup', 'value'): 'The table value to find.',
    ('jsonPointer', 'default'): 'The result when the path is not there. Without it, a missing path is an error.',
}

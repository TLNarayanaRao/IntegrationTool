"""What Studio's XPath function help says beside the sample: possible results, inputs and more cases.

Every case is only an input and an explanation. scripts/build-xpath-catalog.py calculates its result with
the mapping engine, so the help cannot promise something the engine does not do.
"""
from xpath_help_examples import COLLATION, DATE, DATETIME, DURATION, ITEM, OFFSET, QNAME, TIME

TRUE_FALSE = 'true or false.'
E = '()'

# Function: every possible outcome in words, then (explanation, input, input, ...) cases.
DETAILS = {
    'compare': ('-1 when the first text sorts before the second, 0 when both are the same, 1 when the first sorts after the second. '
                'Empty when either input is empty. Capital letters sort before small letters.', [
        ('The same text gives 0.', "'A'", "'A'"),
        ('The first text sorts before the second.', "'A'", "'B'"),
        ('The first text sorts after the second.', "'B'", "'A'"),
        ('Upper and lower case are different. Small letters sort after capitals.', "'a'", "'A'"),
        ('Text is compared character by character, not as numbers: "1" sorts before "9".', "'10'", "'9'"),
        ('Two empty texts are the same.', "''", "''"),
        ('An input without a value gives an empty result, not 0.', E, "'A'"),
        ('A number is not text. Use string(5) or put it in quotes.', "'5'", '5')]),
    'codepoint-equal': ('true when both texts have exactly the same characters, otherwise false. Empty when either input is empty.', [
        ('The same text.', "'SKU-1'", "'SKU-1'"), ('Upper and lower case are different.', "'sku'", "'SKU'"),
        ('An input without a value gives an empty result.', "'A'", E)]),
    'concat': ('One text with all values joined in order. Never empty: values that are missing count as empty text.', [
        ('Numbers are turned into text.', "'Total: '", '12.5'),
        ('A missing value adds nothing.', "'A'", '/orders/none'),
        ('More than two values can be joined.', "'A'", "'-'", "'B'", "'-'", "'C'")]),
    'contains': ('true when the second text occurs anywhere in the first, otherwise false.', [
        ('The part is not in the text.', "'orders.csv'", "'.xml'"),
        ('Upper and lower case are different.', "'orders.CSV'", "'.csv'"),
        ('Every text contains empty text.', "'orders'", "''"),
        ('A missing text counts as empty text.', '/orders/none', "'a'")]),
    'starts-with': ('true when the first text begins with the second, otherwise false.', [
        ('Another beginning.', "'INV-123'", "'ORD-'"), ('Upper and lower case are different.', "'ord-1'", "'ORD'"),
        ('Every text starts with empty text.', "'ORD'", "''")]),
    'ends-with': ('true when the first text ends with the second, otherwise false.', [
        ('Another ending.', "'orders.xml'", "'.csv'"), ('Upper and lower case are different.', "'orders.CSV'", "'.csv'"),
        ('Every text ends with empty text.', "'orders'", "''")]),
    'matches': ('true when any part of the text fits the pattern, otherwise false. Use ^ and $ to test the whole text.', [
        ('Without ^ and $, a part of the text is enough.', "'my ORD-1 order'", "'ORD-[0-9]'"),
        ('With ^ and $ the whole text must fit.', "'my ORD-1 order'", "'^ORD-[0-9]$'"),
        ('A missing text counts as empty text.', E, "'^$'"),
        ('The flag i ignores upper and lower case.', "'ord-1'", "'^ORD'", "'i'"),
        ('Without the flag i the case must fit.', "'ord-1'", "'^ORD'", "''"),
        ('A pattern with a mistake is an error.', "'abc'", "'['")]),
    'replace': ('The text with every match replaced. The text is unchanged when nothing matches.', [
        ('Every match is replaced, not only the first.', "'a-b-c'", "'-'", "'/'"),
        ('$1 and $2 are the parts in brackets.', "'Lovelace, Ada'", "'^(.+), (.+)$'", "'$2 $1'"),
        ('An empty replacement removes the match.', "'A 1 B 2'", "'[0-9 ]'", "''"),
        ('Nothing matches, so the text stays the same.', "'abc'", "'x'", "'y'"),
        ('A pattern that matches empty text is an error.', "'abc'", "'x*'", "'-'"),
        ('The flag i ignores upper and lower case.', "'aBc'", "'b'", "'-'", "'i'")]),
    'tokenize': ('A list with the parts of the text. Empty when the text is empty.', [
        ('Two separators in a row give an empty part.', "'a,,b'", "','"),
        ('The separator is not in the text, so the list has one value.', "'abc'", "','"),
        ('Empty text gives no parts.', "''", "','"),
        ('A dot means any character. Write \\. for a real dot.', "'1.2.3'", "'\\.'"),
        ('The flag i ignores upper and lower case.', "'1x2X3'", "'x'", "'i'")]),
    'string': ('Text. Empty text when the input is empty.', [
        ('true and false become words.', 'true()'), ('An element gives the text inside it.', '/orders/price[1]'),
        ('A path that finds nothing gives empty text.', '/orders/none')]),
    'string-join': ('One text with all values and the separator between them. Empty text when there are no values.', [
        ('Values from the XML.', '/orders/price', "', '"), ('One value has no separator.', "('US')", "', '"),
        ('No values give empty text.', E, "', '"), ('An empty separator joins the values directly.', "('A', 'B')", "''")]),
    'string-length': ('A whole number, 0 or more. 0 for empty text and for no value.', [
        ('Spaces count too.', "' a b '"), ('Empty text.', "''"), ('A path that finds nothing.', '/orders/none')]),
    'normalize-space': ('Text without spaces at both ends and with single spaces inside. Empty text when the input is empty.', [
        ('Only spaces give empty text.', "'   '"), ('Text that is already clean stays the same.', "'ready'"),
        ('A path that finds nothing gives empty text.', '/orders/none')]),
    'normalize-unicode': ('The same text in the requested Unicode form. Two texts that look the same then also compare as the same.', [
        ('Text with only plain letters stays the same.', "'MINA'"), ('NFKC also replaces special signs with plain characters.', "'\u2460 \ufb01'", "'NFKC'"),
        ('A missing text gives empty text.', E), ('Another form is an error.', "'a'", "'ABC'")]),
    'upper-case': ('The text in capital letters. Empty text when the input is empty.', [
        ('Digits and signs stay the same.', "'ord-12b'"), ('A missing text gives empty text.', E)]),
    'lower-case': ('The text in small letters. Empty text when the input is empty.', [
        ('Digits and signs stay the same.', "'ORD-12B'"), ('A missing text gives empty text.', E)]),
    'translate': ('The text with single characters replaced by position. A character without a partner is removed.', [
        ('Each character is replaced by the one in the same position.', "'abcabc'", "'ab'", "'xy'"),
        ('No replacement removes the character.', "'(12) 34'", "'() '", "''"),
        ('Characters that are not listed stay the same.', "'abc'", "'xyz'", "'123'")]),
    'substring': ('A part of the text. Empty text when the start is after the end of the text. Positions start at 1.', [
        ('Without a length you get the rest of the text.', "'ORD-123'", '5'),
        ('A start after the end gives empty text.', "'MINA'", '9'),
        ('Position 0 is before the first character and uses up one of the length.', "'MINA'", '0', '3'),
        ('A length that is too long is no problem.', "'MINA'", '3', '99'),
        ('A length of 0 gives empty text.', "'MINA'", '1', '0')]),
    'substring-before': ('The text before the first match. Empty text when the token is not there.', [
        ('Only the first match counts.', "'a-b-c'", "'-'"), ('The token is not there, so the result is empty text, not the whole text.', "'ORD'", "'-'"),
        ('The text begins with the token.', "'-ORD'", "'-'")]),
    'substring-after': ('The text after the first match. Empty text when the token is not there.', [
        ('Only the first match counts.', "'a-b-c'", "'-'"), ('The token is not there, so the result is empty text.', "'ORD'", "'-'"),
        ('The text ends with the token.', "'ORD-'", "'-'")]),
    'string-to-codepoints': ('A list with one number for each character. Empty for empty text.', [
        ('Characters beyond plain letters have higher numbers.', "'é€'"), ('Empty text gives no values.', "''")]),
    'codepoints-to-string': ('Text with one character for each number. Empty text when there are no numbers.', [
        ('One number gives one character.', '(8364)'), ('No numbers give empty text.', E), ('0 is not a character.', '0')]),
    'encode-for-uri': ('Text that is safe as one part of a web address. Letters, digits and - _ . ~ stay the same.', [
        ('The signs / ? and & are encoded too.', "'a/b?c=1&d'"), ('Nothing to encode.', "'ORD-123'"), ('A missing text gives empty text.', E)]),
    'iri-to-uri': ('A web address with only plain characters. The signs / ? & and # stay the same.', [
        ('Spaces are encoded, slashes are not.', "'a b/c'"), ('Nothing to encode.', "'https://example.org/orders'"), ('A missing text gives empty text.', E)]),
    'escape-html-uri': ('The address with special letters encoded. Spaces and plain characters stay the same.', [
        ('Unlike iri-to-uri, a space stays a space.', "'a b'"), ('A missing text gives empty text.', E)]),
    'resolve-uri': ('A complete web address. Empty when the relative address is empty.', [
        ('.. goes one folder up.', "'../a'", "'https://example.org/b/c'"),
        ('An address that is already complete stays the same.', "'https://mina.example/x'", "'https://example.org/'"),
        ('An input without a value gives an empty result.', E, "'https://example.org/'")]),

    'boolean': ('false for empty text, the number 0, NaN and no value. true for any other text, number or element.', [
        ('Empty text is false.', "''"), ('The word false is text that is not empty, so the result is true. Use xs:boolean to read the word.', "'false'"),
        ('The number 0 is false.', '0'), ('A path that finds nothing is false.', '/orders/none'), ('A path that finds an element is true.', '/orders/price'),
        ('A list with two or more plain values is an error.', '(1, 2)')]),
    'not': ('true when the input counts as false (empty text, 0, no value), otherwise false.', [
        ('true becomes false.', 'true()'), ('Empty text counts as false.', "''"), ('A path that finds nothing counts as false.', '/orders/none'),
        ('Any text counts as true, also the word false.', "'false'")]),
    'true': ('Always true.', []),
    'false': ('Always false.', []),

    'abs': ('The number without its minus sign, 0 or more. Empty when the input is empty.', [
        ('A positive number stays the same.', '12'), ('Zero.', '0'), ('An input without a value gives an empty result.', E),
        ('Text is not a number. Use number(\'5\').', "'5'")]),
    'ceiling': ('The next whole number up. A whole number stays the same.', [
        ('A negative number moves toward zero.', '-3.2'), ('A whole number stays the same.', '4'), ('An input without a value gives an empty result.', E)]),
    'floor': ('The next whole number down. A whole number stays the same.', [
        ('A negative number moves away from zero.', '-3.2'), ('A whole number stays the same.', '4'), ('An input without a value gives an empty result.', E)]),
    'round': ('The nearest whole number. Exactly half goes up.', [
        ('Half goes up.', '2.5'), ('Negative half also goes up, toward zero.', '-2.5'), ('Below half goes down.', '3.4'),
        ('An input without a value gives an empty result.', E)]),
    'round-half-to-even': ('The nearest number with the requested decimals. Exactly half goes to the even digit, as banks do.', [
        ('Half goes to the even number 2.', '2.5'), ('Half goes to the even number 4.', '3.5'),
        ('Two decimals.', '1.005', '2'), ('A negative precision rounds to hundreds.', '1250', '-2'), ('An input without a value gives an empty result.', E)]),
    'number': ('A number, or NaN ("not a number") when the text is not a number. A mapping that writes NaN stops with an error.', [
        ('Spaces around the number are fine.', "' 42 '"), ('Text that is not a number gives NaN.', "'abc'"), ('Empty text gives NaN, not 0.', "''"),
        ('A comma is not accepted.', "'1,234.50'"), ('true is 1 and false is 0.', 'true()'), ('A path that finds nothing gives NaN.', '/orders/none')]),
    'sum': ('The total as a number. 0 when there are no values, or the second input when you give one.', [
        ('A path that finds nothing gives 0.', '/orders/none'), ('Plain numbers.', '(1, 2.5)'),
        ('Text that is not a number is an error.', "(1, 'a')"),
        ('Values are there, so the second input is not used.', '(1, 2)', '0'), ('No values: the second input is the result, here no value.', E, E)]),
    'avg': ('The average as a number. Empty when there are no values.', [
        ('Values from the XML.', '/orders/price'), ('The result can have decimals.', '(1, 2)'), ('No values give an empty result, not 0.', E),
        ('Text that is not a number is an error.', "(1, 'a')")]),
    'max': ('The highest value. For texts, the last in sorting order. Empty when there are no values.', [
        ('Values from the XML are compared as numbers.', '/orders/price'), ('Texts are compared by letters.', "('b', 'a')"), ('No values give an empty result.', E),
        ('Numbers and texts cannot be mixed.', "(1, 'a')")]),
    'min': ('The lowest value. For texts, the first in sorting order. Empty when there are no values.', [
        ('Values from the XML are compared as numbers.', '/orders/price'), ('Texts are compared by letters.', "('b', 'a')"), ('No values give an empty result.', E),
        ('Numbers and texts cannot be mixed.', "(1, 'a')")]),
    'count': ('A whole number, 0 or more.', [
        ('A path that finds nothing gives 0.', '/orders/none'), ('All child elements.', '/orders/*'), ('A list of values.', '(5, 6, 7)')]),

    'distinct-values': ('A list with each value once. Empty when there are no values.', [
        ('Upper and lower case are different values.', "('us', 'US')"), ('1 and 1.0 are the same number. The text 1 is another value.', "(1, 1.0, '1')"),
        ('No values give an empty result.', E)]),
    'empty': ('true when there is no item at all, otherwise false. Empty text is an item, so it gives false.', [
        ('The path finds elements.', '/orders/price'), ('A list without items.', E), ('Empty text is still one item.', "''")]),
    'exists': ('true when there is at least one item, otherwise false. Empty text is an item, so it gives true.', [
        ('The path finds nothing.', '/orders/none'), ('A list without items.', E), ('Empty text is still one item.', "''")]),
    'exactly-one': ('The one item. An error when there is no item, or more than one.', [
        ('No item is an error.', E), ('Two items are an error.', "('A', 'B')")]),
    'one-or-more': ('All items, unchanged. An error when there is no item.', [('One item.', "'A'"), ('No item is an error.', E)]),
    'zero-or-one': ('The item, or empty when there is none. An error when there is more than one.', [
        ('One item.', "'A'"), ('Two items are an error.', "('A', 'B')")]),
    'index-of': ('A list with the positions of the value, starting at 1. Empty when the value is not in the list.', [
        ('The value is not there.', "('A', 'B')", "'C'"), ('One match gives a list with one position.', '(10, 20, 30)', '20'),
        ('Upper and lower case are different.', "('a', 'A')", "'A'")]),
    'insert-before': ('The list with the new items added.', [
        ('A position after the end adds at the end.', "('A', 'B')", '9', "'Z'"), ('A position of 0 or less adds at the start.', "('A', 'B')", '0', "'Z'"),
        ('More than one new item.', "('A', 'D')", '2', "('B', 'C')")]),
    'remove': ('The list without the item at the position. The list is unchanged when the position does not exist.', [
        ('There is no item 9.', "('A', 'B')", '9'), ('The only item is removed.', "'A'", '1')]),
    'reverse': ('The items in opposite order. Empty when there are none.', [('No items.', E), ('Texts.', "('A', 'B')")]),
    'subsequence': ('A part of the list. Empty when the start is after the last item. Positions start at 1.', [
        ('Without a length you get the rest.', "('A', 'B', 'C')", '2'), ('A start after the end gives an empty result.', "('A', 'B')", '9'),
        ('Position 0 is before the first item and uses up one of the length.', '(1, 2, 3)', '0', '2')]),
    'unordered': ('All items. The order is not promised.', [('No items.', E)]),
    'deep-equal': ('true when both inputs have the same items in the same order, also inside elements. Otherwise false.', [
        ('Another order is not equal.', '(1, 2)', '(2, 1)'), ('A number and a text are different.', '1', "'1'"),
        ('Two empty lists are equal.', E, E), ('Elements are compared with their content.', '/orders/price[1]', '/orders/price[2]')]),
    'data': ('The plain values of the items. Empty when there are none.', [('Plain values stay the same.', "('A', 1)"), ('No items.', '/orders/none')]),

    'last': ('A whole number: how many items the current list has. Used in [ ] to pick the last one.', [
        ('The one before the last.', '=/orders/price[last() - 1]/text()')]),
    'position': ('A whole number, starting at 1: the place of the current item. Used in [ ] to pick items.', [
        ('Only the first item.', '=/orders/price[position() = 1]/text()'), ('There is no third item.', '=/orders/price[position() = 3]/text()')]),
    'default-collation': ('The address of the sorting rule used when you give none. Always the plain character order here.', []),
    'static-base-uri': ('Empty in a mapping, because no base address is set.', []),
    'implicit-timezone': ('Always PT0S in MINA: dates without a timezone are read as UTC, on every computer.', []),
    'current-date': ('Today in UTC, such as 2026-03-14Z.', []),
    'current-dateTime': ('The date and time now in UTC, such as 2026-03-14T15:09:26Z.', []),
    'current-time': ('The time now in UTC, such as 15:09:26Z.', []),
    'dateTime': ('One date and time. Empty when either input is empty. An error when both have different timezones.', [
        ('Only one input needs a timezone.', "xs:date('2026-03-14')", "xs:time('10:00:00Z')"),
        ('Different timezones are an error.', "xs:date('2026-03-14Z')", "xs:time('10:00:00+01:00')"),
        ('An input without a value gives an empty result.', E, TIME)]),
    'adjust-date-to-timezone': ('The date in the other timezone. The day can change. Without a timezone input, UTC is used.', [
        ('An empty timezone removes it from the value.', DATE, E), ('A date without a timezone only gets the new one.', "xs:date('2026-03-14')", OFFSET),
        ('A date without a timezone gets UTC.', "xs:date('2026-03-14')"), ('An input without a value gives an empty result.', E)]),
    'adjust-dateTime-to-timezone': ('The same moment in the other timezone. Without a timezone input, UTC is used.', [
        ('An empty timezone removes it from the value.', DATETIME, E),
        ('New York time becomes UTC.', "xs:dateTime('2026-03-14T20:00:00-05:00')"), ('An input without a value gives an empty result.', E)]),
    'adjust-time-to-timezone': ('The time in the other timezone. Without a timezone input, UTC is used.', [
        ('An empty timezone removes it from the value.', TIME, E), ('New York time becomes UTC.', "xs:time('20:00:00-05:00')"), ('An input without a value gives an empty result.', E)]),

    'name': ('The name with its prefix, such as p:item. Empty text when there is no node.', [
        ('An element without a prefix.', '/orders/price[1]'), ('A path that finds nothing.', '/orders/none')]),
    'local-name': ('The name without its prefix, such as item. Empty text when there is no node.', [
        ('An element without a prefix.', '/orders/price[1]'), ('A path that finds nothing.', '/orders/none')]),
    'namespace-uri': ('The namespace address. Empty text when the node has none.', [
        ('An element without a namespace.', '/orders/price[1]'), ('A path that finds nothing.', '/orders/none')]),
    'node-name': ('The name as a qualified name (xs:QName). Empty when there is no node.', [
        ('An element without a prefix.', '/orders/price[1]'), ('A path that finds nothing.', '/orders/none')]),
    'nilled': ('true when the element has xsi:nil="true", false for another element. Empty when the input is not an element.', [
        ('An element with a value.', '/orders/price[1]'), ('A path that finds nothing gives an empty result.', '/orders/none')]),
    'root': ('The top of the XML document. Empty when there is no node.', [('A path that finds nothing gives an empty result.', '/orders/none')]),
    'base-uri': ('The address set with xml:base. Empty when there is none.', [('A path that finds nothing gives an empty result.', '/orders/none')]),
    'document-uri': ('The address of the document. Empty in a mapping, because the XML comes from the message.', []),
    'id': ('The elements with these xml:id values, in document order. Empty when no element has one.', [('No element has this ID.', "'zz'")]),
    'element-with-id': ('The elements with these xml:id values, in document order. Empty when no element has one.', [('No element has this ID.', "'zz'")]),
    'idref': ('The nodes that a schema marks as references to these IDs. Usually empty in a mapping, because it uses no schema.', []),
    'in-scope-prefixes': ('A list of prefixes known at the element. xml is always one of them.', []),
    'lang': ('true when xml:lang of the node is this language or a variant of it, otherwise false.', [
        ('Another language.', "'de'"), ('en-GB is not en-US.', "'en-GB'"), ('Upper and lower case do not matter.', "'EN-us'")]),
    'QName': ('A qualified name (xs:QName).', [
        ('An empty namespace is allowed for a name without a prefix.', "''", "'item'"), ('A prefix needs a namespace.', "''", "'p:item'")]),
    'resolve-QName': ('A qualified name with the namespace the prefix has at the element. An error when the prefix is unknown there. Empty when the name is empty.', [
        ('A name without a prefix.', "'price'", '/orders'), ('The prefix zz is not declared.', "'zz:item'", '/orders'), ('An input without a value gives an empty result.', E, '/orders')]),
    'local-name-from-QName': ('The name without its prefix. Empty when the input is empty.', [('An input without a value gives an empty result.', E)]),
    'namespace-uri-from-QName': ('The namespace address. Empty when the input is empty.', [('An input without a value gives an empty result.', E)]),
    'prefix-from-QName': ('The prefix. Empty when the name has none.', [('A name without a prefix gives an empty result.', "QName('', 'item')")]),
    'namespace-uri-for-prefix': ('The namespace address of the prefix. Empty when the prefix is not declared.', [('The prefix zz is not declared.', "'zz'", '/orders')]),

    'ext:left': ('The first characters of the text. The whole text when it is shorter. Empty text for a length of 0 or less.', [
        ('The text is shorter than the length.', "'AB'", '9'), ('A length of 0.', "'ORD-123'", '0'), ('A missing text gives empty text.', '/orders/none', '3')]),
    'ext:right': ('The last characters of the text. The whole text when it is shorter. Empty text for a length of 0 or less.', [
        ('The text is shorter than the length.', "'AB'", '9'), ('A length of 0.', "'ORD-123'", '0'), ('A missing text gives empty text.', '/orders/none', '3')]),
    'ext:trim': ('The text without spaces, tabs and line breaks at both ends.', [('Spaces inside stay.', "'  a  b  '"), ('Only spaces give empty text.', "'   '")]),
    'ext:upper-case': ('The text in capital letters.', [('Digits and signs stay the same.', "'ord-12b'"), ('A missing text gives empty text.', '/orders/none')]),
    'ext:lower-case': ('The text in small letters.', [('Digits and signs stay the same.', "'ORD-12B'"), ('A missing text gives empty text.', '/orders/none')]),
    'ext:substring-after-last': ('The text after the last match. Empty text when the delimiter is not there.', [
        ('The delimiter is not there.', "'abc'", "'/'"), ('The text ends with the delimiter.', "'a/b/'", "'/'"), ('A file extension.', "'report.2026.csv'", "'.'")]),
    'ext:substring-before-last': ('The text before the last match. Empty text when the delimiter is not there.', [
        ('The delimiter is not there.', "'abc'", "'/'"), ('The text begins with the only delimiter.', "'/a'", "'/'"), ('A file name without its extension.', "'report.2026.csv'", "'.'")]),
    'ext:concat-sequence': ('One text with all values joined directly. Empty text when there are no values.', [('A path that finds nothing.', '/orders/none')]),
    'ext:xor': ('true when exactly one input is true. false when both are true or both are false.', [
        ('Both are true.', 'true()', 'true()'), ('Both are false.', 'false()', 'false()'), ('Only the second is true.', 'false()', 'true()')]),
    'ext:timestamp': ('A whole number: milliseconds since January 1, 1970 in UTC. Always 13 digits today.', []),
    'ext:base64-to-hex': ('Capital hexadecimal text, two characters for each byte. An error when the text is not Base64.', [
        ('Empty text.', "''"), ('Not Base64.', "'@@'")]),
    'ext:hex-to-base64': ('Base64 text. An error when the text is not hexadecimal.', [
        ('Small letters are accepted.', "'4d494e41'"), ('Empty text.', "''"), ('Not hexadecimal.', "'XYZ'")]),
    'project:getMinaProperty': ('The value with its data type: text, number, or true/false. Empty text when the property does not exist.', [
        ('A property with a number.', "'limits.retries'"), ('A property with true or false.', "'audit.enabled'"),
        ('This property does not exist.', "'unknown'"), ('Names are read exactly, also upper and lower case.', "'REGION'")]),
}

# XPath 1.0 has no "no value" and calculates with one kind of number.
_ONE = ' XPath 1.0 shows whole numbers with .0.'
_NAN = [('A path that finds nothing gives NaN ("not a number").', '/orders/none'), ('Text that is not a number gives NaN.', "'abc'")]
XPATH1_ONLY = {
    'ceiling': ('The next whole number up. NaN when the input is not a number.' + _ONE, [*DETAILS['ceiling'][1][:2], *_NAN]),
    'floor': ('The next whole number down. NaN when the input is not a number.' + _ONE, [*DETAILS['floor'][1][:2], *_NAN]),
    'round': ('The nearest whole number. Exactly half goes up. NaN when the input is not a number.' + _ONE, [*DETAILS['round'][1][:3], *_NAN]),
    'sum': ('The total as a number. 0 when the path finds nothing. NaN when one of the elements is not a number.' + _ONE, [
        ('A path that finds nothing gives 0.', '/orders/none'), ('One element has no number, so the total is NaN.', '/orders/*')]),
    'count': ('A whole number, 0 or more.' + _ONE, DETAILS['count'][1][:2]),
    'string-length': ('A whole number, 0 or more. 0 for empty text and for no value.' + _ONE, DETAILS['string-length'][1]),
}

# The properties the live box and the cases read.
PROPERTIES = {'region': 'us-east', 'limits.retries': 3, 'audit.enabled': True}

# Parts of dates, times and durations: what comes out, and one more input.
PARTS = {
    'year': ('A whole number, such as 2026.', None), 'years': ('A whole number of years. 12 months count as a year.', "xs:duration('P14M')"),
    'month': ('A whole number from 1 to 12.', None), 'months': ('A whole number from 0 to 11. 12 months count as a year.', "xs:duration('P14M')"),
    'day': ('A whole number from 1 to 31.', None), 'days': ('A whole number of days. 24 hours count as a day.', "xs:duration('PT50H')"),
    'hours': ('A whole number from 0 to 23.', None), 'minutes': ('A whole number from 0 to 59.', None),
    'seconds': ('A number from 0 to below 60. It can have decimals.', None),
    'timezone': ('The offset from UTC as a duration, such as PT0S for UTC or -PT5H for New York in winter. Empty when the value has no timezone.', None),
}
PART_INPUTS = {
    'date': "xs:date('2026-12-31-05:00')", 'dateTime': "xs:dateTime('2026-12-31T23:05:09-05:00')", 'time': "xs:time('23:05:09-05:00')", 'duration': "xs:duration('PT90S')",
}

# XML Schema constructors: what the value may be, then (explanation, input) cases.
_WHOLE = {
    'byte': (-128, 127), 'short': (-32768, 32767), 'int': (-2147483648, 2147483647), 'long': (-2**63, 2**63 - 1),
    'unsignedByte': (0, 255), 'unsignedShort': (0, 65535), 'unsignedInt': (0, 2**32 - 1), 'unsignedLong': (0, 2**64 - 1),
}
_WORDS = {
    'NCName': 'one XML name without a colon', 'Name': 'one XML name', 'NMTOKEN': 'one word of letters, digits and . - _ :',
    'ID': 'one XML name without a colon', 'IDREF': 'one XML name without a colon', 'ENTITY': 'one XML name without a colon',
}
TYPES = {
    'integer': ('A whole number of any size.', [('Decimals are cut off, not rounded.', '3.9'), ('Text with decimals is not a whole number.', "'3.9'"), ('Not a number.', "'abc'")]),
    'negativeInteger': ('A whole number below 0.', [('0 is not negative.', "'0'")]),
    'nonNegativeInteger': ('A whole number, 0 or more.', [('Below 0 is an error.', "'-1'")]),
    'nonPositiveInteger': ('A whole number, 0 or less.', [('Above 0 is an error.', "'1'")]),
    'positiveInteger': ('A whole number above 0.', [('0 is not positive.', "'0'")]),
    'decimal': ('An exact decimal number, good for amounts.', [('An exponent is not accepted.', "'1.25E2'"), ('Not a number.', "'abc'")]),
    'double': ('A number with an exponent range, INF, -INF or NaN.', [('INF means endless.', "'INF'"), ('NaN means not a number.', "'NaN'"), ('Not a number.', "'abc'")]),
    'float': ('A number with an exponent range and fewer digits than xs:double, INF, -INF or NaN.', [('INF means endless.', "'INF'"), ('Not a number.', "'abc'")]),
    'boolean': ('true for true and 1. false for false and 0. An error for any other text.', [
        ('1 is true.', "'1'"), ('0 is false.', "'0'"), ('Unlike boolean(), the word false is read as false.', "'false'"), ('Other words are an error.', "'yes'")]),
    'string': ('Text.', [('A number becomes text.', '12.5'), ('true becomes a word.', 'true()')]),
    'normalizedString': ('Text in which tabs and line breaks are spaces.', [('Spaces stay as they are.', "' a  b '")]),
    'token': ('Text without spaces at both ends and with single spaces inside.', [('Only spaces give empty text.', "'   '")]),
    'untypedAtomic': ('The value as text without a type, as it comes from XML without a schema.', [('A number.', '12.5')]),
    'language': ('A language code such as en or en-US.', [('Not a language code.', "'english_US'")]),
    'anyURI': ('A web address or path, as written.', [('A path is accepted too.', "'../orders'")]),
    'QName': ('A qualified name. The prefix must be declared in the XML.', [('A name without a prefix.', "'item'"), ('The prefix zz is not declared.', "'zz:item'")]),
    'date': ('A date (yyyy-mm-dd), with or without a timezone.', [
        ('Without a timezone.', "'2026-03-14'"), ('A date and time gives its date.', "xs:dateTime('2026-03-14T15:09:26Z')"),
        ('This day does not exist.', "'2026-02-30'"), ('Another date format is an error.', "'14/03/2026'")]),
    'dateTime': ('A date and time (yyyy-mm-ddThh:mm:ss), with or without decimals and a timezone.', [
        ('Without a timezone.', "'2026-03-14T15:09:26'"), ('A date gets the time 00:00:00.', "xs:date('2026-03-14')"),
        ('A space instead of the T is an error.', "'2026-03-14 15:09:26'")]),
    'time': ('A time (hh:mm:ss), with or without decimals and a timezone.', [
        ('24:00:00 is the start of the day.', "'24:00:00'"), ('Seconds are needed.', "'15:09'"), ('Hours end at 23.', "'25:00:00'")]),
    'duration': ('A length of time such as P1Y2M3DT4H5M6S.', [('Fifteen minutes. Before minutes a T is needed.', "'PT15M'"), ('A negative duration.', "'-P1D'"), ('Not a duration.', "'15 minutes'")]),
    'dayTimeDuration': ('A length of time in days, hours, minutes and seconds.', [('36 hours are one day and 12 hours.', "'PT36H'"), ('Months are not accepted.', "'P1M'")]),
    'yearMonthDuration': ('A length of time in years and months.', [('14 months are one year and two months.', "'P14M'"), ('Days are not accepted.', "'P1D'")]),
    'gYear': ('A year.', [('Two digits are not a year.', "'26'")]),
    'gYearMonth': ('A year and month.', [('There is no month 13.', "'2026-13'")]),
    'gMonth': ('A month, written with two dashes.', [('There is no month 13.', "'--13'")]),
    'gMonthDay': ('A month and day, written with two dashes.', [('February 29 is accepted.', "'--02-29'")]),
    'gDay': ('A day of the month, written with three dashes.', [('There is no day 32.', "'---32'")]),
    'hexBinary': ('Bytes as hexadecimal text in capital letters.', [('Small letters are accepted.', "'4d49'"), ('Not hexadecimal.', "'XYZ'")]),
    'base64Binary': ('Bytes as Base64 text.', [('Not Base64.', "'@@'")]),
    'NMTOKENS': ('A list with one value for each word.', [('One word.', "'ORD-1'")]),
    'IDREFS': ('A list with one value for each word.', [('One word.', "'a1'")]),
    'ENTITIES': ('A list with one value for each word.', [('One word.', "'first'")]),
}
for _name, (_low, _high) in _WHOLE.items():
    TYPES[_name] = (f'A whole number from {_low} to {_high}. An error outside this range.', [
        ('The highest number.', f"'{_high}'"), ('One more is an error.', f"'{_high + 1}'"), ('Not a number.', "'abc'")])
for _name, _what in _WORDS.items():
    TYPES[_name] = (f'Text that is {_what}.', [('A space is not allowed.', "'two words'")])
TYPES = {name: (returns + ' Empty when the input is empty.', [*cases, ('An input without a value gives an empty result.', E)])
         for name, (returns, cases) in TYPES.items()}

# What each input means, by its label. INPUTS_FOR has the wording one function needs instead.
INPUTS = {
    'text': 'The text to work on.', 'first text': 'The first text.', 'second text': 'The text to compare or join with the first.',
    'token': 'The text to look for. It is found as written, not as a pattern.', 'delimiter': 'The text to look for. It is found as written, not as a pattern.',
    'substring': 'The part to look for.', 'prefix': 'The beginning to look for.', 'suffix': 'The ending to look for.',
    'collation': 'The address of a sorting rule. Leave this form out unless you need another rule.',
    'pattern': 'A regular expression, such as [0-9]+ for digits.',
    'flags': 'Letters that change the search: i ignores upper and lower case, m makes ^ and $ work per line, s lets a dot match line breaks, x ignores spaces in the pattern.',
    'replacement': 'The new text. $1 to $9 insert the parts in brackets.',
    'characters': 'The single characters to replace.', 'replacements': 'The new characters, in the same positions.',
    'start': 'The first position, starting at 1.', 'length': 'How many to take. It can be larger than what is there.',
    'values': 'A list of values, or a path that finds several.', 'items': 'A list of items, or a path that finds them.',
    'value': 'The value to work on.', 'separator': 'The text to put between the values.', 'number': 'The number to work on.',
    'precision': 'How many decimals to keep. A negative number rounds to tens or hundreds.',
    'first items': 'The first list.', 'second items': 'The list to compare with.', 'search value': 'The value to find.',
    'position': 'The place in the list, starting at 1.', 'new items': 'One or more items to add.', 'code points': 'Character numbers, such as 65 for A.',
    'normalization form': 'NFC (the usual form), NFD, NFKC or NFKD.', 'empty result': 'The result when there are no values.',
    'node': 'A path to an element or attribute.', 'element': 'A path to an element.', 'document node': 'The document, written as /.',
    'ID values': 'One or more xml:id values.', 'language': 'A language code such as en or en-US.', 'QName': 'A qualified name, made with QName() or node-name().',
    'qualified name': 'A name, with or without a prefix.', 'namespace URI': 'The address of the namespace.', 'URI': 'A web address.', 'IRI': 'A web address that may have special letters.',
    'relative URI': 'The address to complete.', 'base URI': 'The complete address to start from.', 'property name': 'The full name of the project property.',
    'left': 'The first condition.', 'right': 'The second condition.', 'argument 1': 'The first input.', 'argument 2': 'The second input.',
    'date': "A date, such as xs:date('2026-03-14').", 'time': "A time, such as xs:time('10:00:00').", 'dateTime': "A date and time, such as xs:dateTime('2026-03-14T10:00:00Z').",
    'date and time': "A date and time, such as xs:dateTime('2026-03-14T10:00:00Z').", 'duration': "A duration, such as xs:duration('P1DT2H').",
    'timezone': "The offset from UTC, such as xs:dayTimeDuration('-PT5H'). Empty () removes the timezone.",
}
INPUTS_FOR = {
    ('namespace-uri-for-prefix', 'prefix'): 'The prefix to look up, without the colon.',
    ('tokenize', 'pattern'): 'A regular expression for the separator, such as , or \\s+ for spaces.',
    ('boolean', 'value'): 'Any value or path.', ('not', 'value'): 'Any value or path.',
    ('ext:left', 'length'): 'How many characters to take from the start.', ('ext:right', 'length'): 'How many characters to take from the end.',
}

# The signature's types in plain words. A question mark means the value may be missing.
TYPE_WORDS = {
    'xs:string': 'text', 'xs:integer': 'whole number', 'xs:numeric': 'number', 'xs:double': 'number', 'xs:float': 'number', 'xs:decimal': 'decimal number',
    'xs:boolean': 'true or false', 'xs:anyURI': 'web address', 'xs:QName': 'qualified name', 'xs:NCName': 'name', 'xs:date': 'date', 'xs:time': 'time',
    'xs:dateTime': 'date and time', 'xs:duration': 'duration', 'xs:dayTimeDuration': 'duration in days to seconds', 'xs:yearMonthDuration': 'duration in years and months',
    **dict.fromkeys(('xs:byte', 'xs:short', 'xs:int', 'xs:long', 'xs:unsignedByte', 'xs:unsignedShort', 'xs:unsignedInt', 'xs:unsignedLong',
                     'xs:negativeInteger', 'xs:nonNegativeInteger', 'xs:nonPositiveInteger', 'xs:positiveInteger'), 'whole number'),
    **dict.fromkeys(('xs:Name', 'xs:ID', 'xs:IDREF', 'xs:ENTITY'), 'name'),
    **dict.fromkeys(('xs:NMTOKEN', 'xs:normalizedString', 'xs:token', 'xs:untypedAtomic', 'xs:language'), 'text'),
    'xs:hexBinary': 'hexadecimal text', 'xs:base64Binary': 'Base64 text', 'xs:gYear': 'year', 'xs:gYearMonth': 'year and month',
    'xs:gMonth': 'month', 'xs:gMonthDay': 'month and day', 'xs:gDay': 'day of the month',
    'xs:anyAtomicType': 'plain value', 'item()': 'value or node', 'node()': 'node', 'element()': 'element',
}


def type_words(kind):
    """xs:string? becomes "text, may be empty"."""
    count = {'?': ', may be empty', '*': ', any number of them', '+': ', one or more'}.get(kind[-1], '')
    bare = kind[:-1] if count else kind
    return TYPE_WORDS.get(bare, bare.removeprefix('xs:') + ' value') + count


def signature_types(signature):
    """The input types and the result type of "function(a, b) as c"."""
    inputs, _, result = signature.removeprefix('function(').rpartition(') as ')
    return [part for part in inputs.split(', ') if part and part != '...'], result


def details_for(name):
    """(possible results, cases) for one function name."""
    if name in DETAILS: return DETAILS[name]
    if name.startswith('xs:'): return TYPES[name[3:]]
    part, _, source = name.partition('-from-')
    returns, more = PARTS[part]
    cases = [('Another value.', PART_INPUTS[source])]
    if source == 'duration' and more: cases = [('Larger units are used first.', more), ('Ninety seconds.', PART_INPUTS['duration'])]
    if part == 'timezone': cases.append(('A value without a timezone gives an empty result.', {'date': "xs:date('2026-03-14')", 'dateTime': "xs:dateTime('2026-03-14T10:00:00')", 'time': "xs:time('10:00:00')"}[source]))
    cases += [('An input without a value gives an empty result.', E),
              ('Text is not a ' + TYPE_WORDS['xs:' + source] + '. Convert it with xs:' + source + '(...).', "'2026-03-14'" if source != 'duration' else "'PT90S'")]
    return (returns if 'Empty when' in returns else returns + ' Empty when the input is empty.'), cases

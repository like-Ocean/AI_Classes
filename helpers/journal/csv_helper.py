import csv
import io


def safe_cell(value):
    text = '' if value is None else str(value)
    if text and (text[0] in '\t\r\n' or text.lstrip().startswith(('=', '+', '-', '@'))):
        return "'" + text
    return text


def render_csv(columns, rows):
    output = io.StringIO(newline='')
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(columns)
    writer.writerows([safe_cell(row.get(column)) for column in columns] for row in rows)
    return '\ufeff' + output.getvalue()

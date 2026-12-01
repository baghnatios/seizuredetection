"""Extract the numeric scoring columns from the team's 11-page survey PDF.

Keep the original PDF in an approved location. This script exports only the
values used by the fit, social acceptance, and comfort figures.
"""
import argparse
import csv
from pathlib import Path
import re


def extract(path):
    from pypdf import PdfReader

    pdf = PdfReader(path)
    if len(pdf.pages) != 11:
        raise ValueError("Expected the 11-page design-testing response export")
    pages = [page.extract_text().splitlines() for page in pdf.pages]
    rows = [page[1:] for page in pages]
    if any(len(rows[i]) != 16 for i in range(1, 11)):
        raise ValueError("Expected 16 aligned response rows on each scoring page")

    # The PDF wraps the form horizontally. The first WEAR item shares a page
    # with free text, so take its final numeric token and discard everything else.
    head_sizes = [float(re.search(r"(\d+(?:\.\d+)?)\s*(?:inches|inch|in)?\s*$", row, re.I)[1])
                  for row in rows[1]]
    fit_rows = [row.split() for row in rows[2]]
    wear_first = [int(re.search(r"([1-6])\s*$", row)[1]) for row in rows[3]]
    numeric = [[[int(word) for word in row.split()] for row in page] for page in rows[4:]]
    for i, (fit, contact, setup) in enumerate(fit_rows):
        wear = [wear_first[i], *[value for page in numeric[:4] for value in page[i]], numeric[4][i][0]]
        comfort = numeric[4][i][1:] + numeric[5][i] + numeric[6][i]
        if len(wear) != 14 or len(comfort) != 6:
            raise ValueError("Unexpected questionnaire column count")
        if not all(1 <= x <= 6 for x in wear) or not all(0 <= x <= 10 for x in comfort):
            raise ValueError("A questionnaire response was outside its expected scale")
        yield [head_sizes[i], int(fit == "Yes"), int(contact == "Yes"), int(setup), *wear, *comfort]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_pdf", type=Path)
    parser.add_argument("output_csv", type=Path)
    args = parser.parse_args()
    header = ["head_circumference_in", "reported_fit", "reported_contact", "setup_rating",
              *[f"wear_{i}" for i in range(1, 15)],
              "emotion", "attachment", "harm", "perceived_change", "movement", "anxiety"]
    # Sort the published scores so the output does not preserve testing order.
    records = sorted(extract(args.input_pdf))
    with args.output_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(records)


if __name__ == "__main__":
    main()

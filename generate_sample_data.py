from functools import lru_cache
from io import BytesIO

import pandas as pd


def inventory_frame(updated: bool = False) -> pd.DataFrame:
    data = {
        "Item Name": ["Mug", "Plate", "Vase", "Bowl", "Teapot"],
        "Clay Body": ["Speckled Buff", "B-Mix", "Red Clay", "Speckled Buff", "B-Mix"],
        "Glaze Name": ["Olive Satin", "Warm Alabaster", "Copper Red", "Celadon", "Shino"],
        "Price": [24.0, 32.0, 48.0, 18.0, 75.0],
        "Stock Quantity": [12, 8, 4, 15, 3]
    }
    if updated:
        platter = ("Platter", "B-Mix", "Warm Alabaster", 95.0, 2)
        for values, value in zip(data.values(), platter):
            values.append(value)
        data["Firing Temperature"] = ["Cone 6", "Cone 6", "Cone 10", "Cone 6", "Cone 6", "Cone 6"]
        data["Artist Signature"] = ["ENOLA", "ENOLA", "S.S.", "ENOLA", "S.S.", "ENOLA"]
    return pd.DataFrame(data)


@lru_cache(maxsize=2)
def sample_workbook(updated: bool = False) -> bytes:
    output = BytesIO()
    inventory_frame(updated).to_excel(output, index=False, engine="openpyxl")
    return output.getvalue()


def create_sample_files():
    for filename, updated in (("inventory.xlsx", False), ("inventory_updated.xlsx", True)):
        with open(filename, "wb") as workbook:
            workbook.write(sample_workbook(updated))
        print(f"Created {filename}.")


if __name__ == "__main__":
    create_sample_files()

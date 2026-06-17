import pandas as pd

def create_sample_files():
    # 1. Base Inventory Data
    base_data = {
        "Item Name": ["Mug", "Plate", "Vase", "Bowl", "Teapot"],
        "Clay Body": ["Speckled Buff", "B-Mix", "Red Clay", "Speckled Buff", "B-Mix"],
        "Glaze Name": ["Olive Satin", "Warm Alabaster", "Copper Red", "Celadon", "Shino"],
        "Price": [24.0, 32.0, 48.0, 18.0, 75.0],
        "Stock Quantity": [12, 8, 4, 15, 3]
    }
    
    df_base = pd.DataFrame(base_data)
    df_base.to_excel("inventory.xlsx", index=False)
    print("Created 'inventory.xlsx' successfully.")
    
    # 2. Updated Inventory Data (Contains extra columns to trigger schema alteration check)
    updated_data = {
        "Item Name": ["Mug", "Plate", "Vase", "Bowl", "Teapot", "Platter"],
        "Clay Body": ["Speckled Buff", "B-Mix", "Red Clay", "Speckled Buff", "B-Mix", "B-Mix"],
        "Glaze Name": ["Olive Satin", "Warm Alabaster", "Copper Red", "Celadon", "Shino", "Warm Alabaster"],
        "Price": [24.0, 32.0, 48.0, 18.0, 75.0, 95.0],
        "Stock Quantity": [12, 8, 4, 15, 3, 2],
        "Firing Temperature": ["Cone 6", "Cone 6", "Cone 10", "Cone 6", "Cone 6", "Cone 6"],
        "Artist Signature": ["ENOLA", "ENOLA", "S.S.", "ENOLA", "S.S.", "ENOLA"]
    }
    
    df_updated = pd.DataFrame(updated_data)
    df_updated.to_excel("inventory_updated.xlsx", index=False)
    print("Created 'inventory_updated.xlsx' (with extra columns) successfully.")

if __name__ == "__main__":
    create_sample_files()

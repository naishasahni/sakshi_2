from backend.analysis.damage import analyse_claim

for folder in ["data", "data_sim"]:
    print("==", folder)
    for c in [f"C{i}" for i in range(1, 9)]:
        print(c, analyse_claim(c, folder)["signal"])
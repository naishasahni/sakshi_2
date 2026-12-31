from backend.analysis.damage import analyse_claim
for folder in ["data", "data_sim"]:
    print("==", folder)
    for pid in ["P1", "P2", "P3"]:
        a = analyse_claim(pid, folder)
        print(pid, a["signal"], round(a["D"], 3), round(a["ci_low"], 3), round(a["ci_high"], 3))
        print("   ", a["reasons"])
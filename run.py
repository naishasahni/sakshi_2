import pandas as pd
df = pd.read_csv("data/ndvi_timeseries.csv", parse_dates=["date"])
print(df.groupby([df.pid, df.date.dt.year]).size().unstack())
print(df.ndvi.describe().round(2))
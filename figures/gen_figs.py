#!/usr/bin/env python3
"""Generate report figures from traced JSON/DB evidence. No invented numbers."""
import json, sqlite3, pathlib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT/"figures"
plt.rcParams.update({"font.family":"serif","font.serif":["Times New Roman","DejaVu Serif"],"font.size":10,"axes.titlesize":11,"axes.titleweight":"bold","axes.labelsize":10,"legend.fontsize":8.5,"legend.frameon":False,"figure.dpi":300,"savefig.dpi":300,"savefig.bbox":"tight","axes.spines.top":False,"axes.spines.right":False,"axes.grid":True,"grid.alpha":0.15,"lines.linewidth":1.8,"lines.markersize":5})
COLORS=["#264653","#2A9D8F","#E9C46A","#F4A261","#E76F51","#0072B2","#56B4E9","#8C8C8C"]
def save(fig,name):
    fig.savefig(OUT/f"{name}.pdf"); fig.savefig(OUT/f"{name}.png",dpi=300); plt.close(fig); print(name)

# 1 timeline + retailer coverage from run14 DB (read-only)
con=sqlite3.connect(f"file:{ROOT}/data/processed/catalog_expanded_run14.sqlite?mode=ro",uri=True)
cur=con.cursor()
days=cur.execute("select substr(observed_at_utc,1,10),count(*) from price_observations group by 1 order by 1").fetchall()
fig,ax=plt.subplots(figsize=(6.75,2.8))
ax.bar([d[0] for d in days],[d[1] for d in days],color=COLORS[1],edgecolor="white")
for x,y in zip([d[0] for d in days],[d[1] for d in days]): ax.text(x,y+40,f"{y:,}".replace(","," "),ha="center",fontsize=8,color="#264653")
ax.set_ylabel("Observations de prix / jour"); ax.set_xlabel("Date d'observation (UTC)"); ax.set_title("Chronologie de collecte — observations par jour (run14)")
ax.tick_params(axis='x',rotation=30); ax.set_ylim(0,max(d[1] for d in days)*1.15)
save(fig,"fig_timeline")

ret=cur.execute("select retailer_id,count(*) from listings group by 1 order by 2 desc").fetchall()
fig,ax=plt.subplots(figsize=(6.75,3.2))
labels=[r[0] for r in ret]; vals=[r[1] for r in ret]
bars=ax.barh(labels[::-1],vals[::-1],color=COLORS[0],edgecolor="white",height=0.6)
for b,v in zip(bars,vals[::-1]): ax.text(v+20,b.get_y()+b.get_height()/2,f"{v:,}".replace(","," "),va="center",fontsize=8)
ax.set_xlabel("Listings distincts (run14, n = 3 165)"); ax.set_title("Couverture par enseigne — listings dans le snapshot run14"); ax.set_xlim(0,max(vals)*1.18)
save(fig,"fig_retailer_coverage")

# 2 matching results CV/test F1 run11
rep=json.load(open(ROOT/"data/processed/training_run11_fullsign_v82/report.json"))
models=rep["matching_evaluation"]["models"]
names={"tfidf_cosine":"TF-IDF cosinus seul","logistic_regression":"Logistic Regression","hist_gradient_boosting":"HistGradientBoosting"}
cv=[models[k]["cv_mean_metrics"]["f1"] for k in names]; te=[models[k]["test"]["metrics"]["f1"] for k in names]
fig,ax=plt.subplots(figsize=(6.75,2.9)); x=np.arange(len(names)); w=0.38
b1=ax.bar(x-w/2,cv,w,label="CV groupée par familles (moyenne)",color=COLORS[1],edgecolor="white")
b2=ax.bar(x+w/2,te,w,label="Test tenu (20 % familles)",color=COLORS[4],edgecolor="white")
for bars in (b1,b2):
    for b in bars: ax.text(b.get_x()+b.get_width()/2,b.get_height()+0.02,f"{b.get_height():.3f}",ha="center",fontsize=8)
ax.set_xticks(x); ax.set_xticklabels([names[k] for k in names]); ax.set_ylabel("F1-score (classe positive)"); ax.set_ylim(0,1.18); ax.legend(loc="lower left"); ax.set_title("Appariement — F1 CV et test par modèle (run11 ; voir raccourci §6)")
save(fig,"fig_matching_results")

# 3 SHAP top10
sh=json.load(open(ROOT/"data/processed/shap_analysis_20261212.json"))
rank=sh["feature_ranking_by_mean_abs_shap_aggregated_to_29_raw_features"][:10]
fig,ax=plt.subplots(figsize=(6.75,3.4))
feats=[r["feature"] for r in rank][::-1]; vals=[r["mean_abs_shap"] for r in rank][::-1]
bars=ax.barh(feats,vals,color=COLORS[4],edgecolor="white",height=0.6)
for b,v in zip(bars,vals): ax.text(v+0.03,b.get_y()+b.get_height()/2,f"{v:.2f}",va="center",fontsize=8)
ax.set_xlabel("Mean |SHAP| (log-odds, in-sample)"); ax.set_title("Explication SHAP du matcher — top 10 features (LinearExplainer, in-sample)"); ax.set_xlim(0,max(vals)*1.2)
save(fig,"fig_shap")

# 4 hard slices A/B/D + C non-labellisé
h=json.load(open(ROOT/"data/processed/hard_matching_test_20261212.json"))
sets=h["sets"]
order=["A","B","D"]; acc=[sets[s]["metrics"]["accuracy"]*100 for s in order]; ns=[sets[s]["metrics"]["n"] for s in order]
fig,ax=plt.subplots(figsize=(6.75,2.9))
labs=["A — même réf.,\nconflit spéc. (n=94)","B — réf. quasi ident.\n≠ (n=2 256)","D — même réf.,\nformat seul (n=9)"]
bars=ax.bar(labs,acc,color=[COLORS[4],COLORS[1],COLORS[0]],edgecolor="white",width=0.55)
for b,v,n in zip(bars,acc,ns): ax.text(b.get_x()+b.get_width()/2,v+0.4,f"{v:.1f} %\n(n={n:,})".replace(","," "),ha="center",fontsize=8)
ax.set_ylabel("Exactitude vs labels provisoires (%)"); ax.set_ylim(0,118); ax.set_title("Tranches dures du matching — exactitude (labels provisoires, pas or humain)")
ax.text(0.99,0.08,"C : référence manquante, n=2 822 — non labellisé, exactitude N/A (P(same) moyenne 0,00013)",transform=ax.transAxes,ha="right",fontsize=7.5,style="italic",
        bbox=dict(boxstyle="round,pad=0.3",fc="#F4F4F4",ec="#999999"))
save(fig,"fig_hard_slices")
print("done days",days)

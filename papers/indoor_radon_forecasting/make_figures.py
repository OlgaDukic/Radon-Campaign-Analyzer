"""Generate the manuscript's five figures and two supplementary figures."""
from __future__ import annotations
from pathlib import Path
from datetime import timedelta
import argparse
import csv
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
import run_analysis as analysis

ROOT = Path(__file__).resolve().parent
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9,
                    "axes.spines.top": False, "axes.spines.right": False,
                    "axes.labelsize": 9, "legend.fontsize": 8,
                    "pdf.fonttype": 42, "ps.fonttype": 42,
                    "savefig.facecolor": "white", "figure.facecolor": "white"})
MODEL_STYLE = {
    analysis.REDUCED: ("Reduced Kalman", "-", "o", 1.8, "black"),
    analysis.GENERIC: ("Local-level Kalman", "--", "s", 1.4, "0.3"),
    "persistence": ("Persistence", ":", "^", 1.1, "0.45"),
    "rolling_mean_3": ("Rolling mean", "-.", "v", 1.1, "0.55"),
    "ridge_autoregressive": ("Ridge autoregression", (0, (5, 1, 1, 1, 1, 1)), "D", 1.1, "0.65"),
}

def load(name, data_dir):
    with (data_dir/f"{name}.csv").open(encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))

def finish(fig, name, destination):
    for extension in ["pdf", "png"]:
        fig.savefig(destination/f"{name}.{extension}", dpi=300, bbox_inches="tight", pad_inches=.12)
    fig.savefig(destination/f"{name}.tiff", dpi=600, bbox_inches="tight", pad_inches=.12,
                pil_kwargs={"compression": "tiff_lzw"})
    plt.close(fig)

def time_axis(ax, hours=False, maxticks=6):
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=maxticks))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b\n%H:%M" if hours else "%d %b"))
    ax.set_xlabel("Stored time (UTC)")

def draw(data_dir, destination):
    destination.mkdir(parents=True, exist_ok=True)
    measurements, cycles = analysis.inputs()
    comparison = load("Primary_model_comparison", data_dir)
    forecasts = load("Primary_forecasts", data_dir)
    r_sensitivity = load("Observation_variance_sensitivity", data_dir)
    fig, axes = plt.subplots(2, 1, figsize=(7.1, 5.6))
    for ax, cycle in zip(axes, cycles):
        rows = analysis.ss._rows_in_cycle(measurements, cycle)
        ax.plot([r["measured_at"] for r in rows], [r["radon_bq_m3"] for r in rows], color="black", lw=1)
        ax.axvline(cycle.rapid_removal_start, color="0.4", ls="--", lw=.9)
        ax.axvline(cycle.rapid_removal_end, color="0.6", ls=":", lw=.9)
        ax.set_ylabel("Radon (Bq m$^{-3}$)")
        ax.set_title(cycle.cycle_label, loc="left", fontsize=10)
        time_axis(ax)
    fig.tight_layout(h_pad=1.8)
    finish(fig, "Figure_1", destination)

    fig, ax = plt.subplots(figsize=(7.1, 4.9))
    ax.set(xlim=(0,10), ylim=(0,8)); ax.axis("off")
    def box(x,y,w,h,label):
        ax.add_patch(FancyBboxPatch((x,y),w,h,boxstyle="round,pad=0.08,rounding_size=0.08",
                                   ec="black",fc="white",lw=.8))
        ax.text(x+w/2,y+h/2,label,ha="center",va="center",fontsize=8.5,linespacing=1.3)
    def arrow(a,b):
        ax.add_patch(FancyArrowPatch(a,b,arrowstyle="-|>",mutation_scale=12,lw=.9,color="black"))
    box(2.1,6.65,5.8,1.05,"Radon measurements and documented phases\nTwo cycle-transfer directions")
    box(.35,4.65,4.2,1.15,"Development cycle\nFit transitions\nSelect Q and ridge penalty")
    box(5.45,4.65,4.2,1.15,"Evaluation cycle\nUpdate state with\ncurrent measurement")
    arrow((4,6.65),(2.45,5.8));arrow((6,6.65),(7.55,5.8));arrow((4.55,5.23),(5.45,5.23))
    box(.35,2.45,4.2,1.2,"Comparison models\nPersistence, rolling mean, ridge,\nlocal-level Kalman and open loop")
    box(5.45,2.45,4.2,1.2,"Direct forecasts: 1, 3 and 6 h\nHold issue-time phase\nthroughout horizon\nPredictive variance: P + R")
    arrow((7.55,4.65),(7.55,3.65));arrow((2.45,4.65),(2.45,3.65))
    box(2.1,.35,5.8,1.2,"Common forecast-origin and target pairs\nPoint errors and future-reading intervals\nSensitivity to R and phase boundaries")
    arrow((2.45,2.45),(4,.35+1.2));arrow((7.55,2.45),(6,.35+1.2))
    finish(fig, "Figure_2", destination)

    fig, axes = plt.subplots(2,2,figsize=(7.1,6))
    for row,e in enumerate(["Experiment A","Experiment B"]):
        for col,metric in enumerate(["MAE","RMSE"]):
            ax=axes[row,col]
            for model,style in MODEL_STYLE.items():
                label,ls,marker,lw,color=style
                group=sorted([r for r in comparison if r["experiment"]==e and r["model"]==model],key=lambda x:int(x["horizon"][0]))
                ax.plot([1,3,6],[float(r[metric]) for r in group],label=label,ls=ls,marker=marker,lw=lw,color=color,ms=4)
            ax.set(xlabel="Forecast horizon (h)",ylabel=metric+" (Bq m$^{-3}$)",xticks=[1,3,6])
            ax.set_title(e,loc="left",fontsize=10)
    handles,labels=axes[0,0].get_legend_handles_labels()
    fig.legend(handles,labels,loc="lower center",ncol=3,frameon=False,bbox_to_anchor=(.5,-.015))
    fig.tight_layout(rect=(0,.075,1,1),h_pad=1.4,w_pad=1.5)
    finish(fig, "Figure_3", destination)

    fig,ax=plt.subplots(figsize=(6.4,3.8))
    for i,e in enumerate(["Experiment A","Experiment B"]):
        values=[float(next(r for r in comparison if r["experiment"]==e and r["horizon"]=="1h" and r["model"]==m)["MAE"])
                for m in [analysis.OPEN,analysis.REDUCED]]
        for j,value in enumerate(values):
            x=i+(j-.5)*.3
            ax.bar(x,value,width=.27,color="white" if j==0 else "0.4",edgecolor="black",hatch="///" if j==0 else None,
                   label=["Open loop","Sequential updating"][j] if i==0 else None)
            ax.text(x,value+1,f"{value:.2f}",ha="center",fontsize=9)
    ax.set(xticks=[0,1],xticklabels=["Experiment A","Experiment B"],ylabel="One-hour MAE (Bq m$^{-3}$)",ylim=(0,72))
    ax.legend(frameon=False,loc="upper left")
    fig.tight_layout()
    finish(fig,"Figure_4",destination)

    fig,axes=plt.subplots(2,2,figsize=(7.1,5.6))
    for col,e in enumerate(["Experiment A","Experiment B"]):
        for h,style in zip(["1h","3h","6h"],[("-","o"),("--","s"),(":","^")]):
            group=sorted([r for r in r_sensitivity if r["experiment"]==e and r["horizon"]==h],key=lambda x:float(x["R"]))
            for row,metric in enumerate(["MAE","coverage"]):
                ax=axes[row,col]
                ax.plot([0,1,2],[float(r[metric]) for r in group],color="black",ls=style[0],marker=style[1],label=h.replace("h"," h"),lw=1.3,ms=4)
                ax.set(xticks=[0,1,2],xticklabels=["25","100","400"],xlabel="Observation variance R ((Bq m$^{-3}$)$^2$)")
        axes[0,col].set_title(e,loc="left",fontsize=10)
        axes[0,col].set_ylabel("MAE (Bq m$^{-3}$)")
        axes[1,col].set(ylabel="Empirical coverage",ylim=(.76,1.01))
        axes[1,col].axhline(.95,color="0.55",ls="-.",lw=.8)
    handles,labels=axes[0,0].get_legend_handles_labels()
    fig.legend(handles,labels,frameon=False,ncol=3,fontsize=8,
               loc="lower center",bbox_to_anchor=(.5,-.005))
    fig.tight_layout(rect=(0,.065,1,1),h_pad=1.4,w_pad=1.5)
    finish(fig,"Figure_5",destination)

    for i,e in enumerate(["Experiment A","Experiment B"]):
        test=cycles[1] if i==0 else cycles[0]
        fig,axes=plt.subplots(3,2,figsize=(7.1,8.3))
        for row,h in enumerate(["1h","3h","6h"]):
            group=sorted([r for r in forecasts if r["experiment"]==e and r["horizon"]==h and r["model"]==analysis.REDUCED],
                         key=lambda r:r["target_timestamp"])
            generic=sorted([r for r in forecasts if r["experiment"]==e and r["horizon"]==h and r["model"]==analysis.GENERIC],
                           key=lambda r:r["target_timestamp"])
            times=[analysis.parse(r["target_timestamp"]) for r in group]
            for col in [0,1]:
                ax=axes[row,col]
                ax.fill_between(times,[float(r["observation_lower"]) for r in group],[float(r["observation_upper"]) for r in group],
                                color="0.88",label="95% future-reading interval")
                ax.plot(times,[float(r["observed_value"]) for r in group],color="black",lw=.8,label="Observed")
                ax.plot(times,[float(r["forecast_mean"]) for r in group],color="0.25",lw=1.2,ls="--",label="Reduced Kalman")
                ax.plot(times,[float(r["forecast_mean"]) for r in generic],color="0.55",lw=.9,ls=":",label="Local-level Kalman")
                ax.axvline(test.rapid_removal_start,color="0.5",ls="-.",lw=.7)
                ax.set_ylabel("Radon (Bq m$^{-3}$)")
                ax.set_title(h.replace("h"," h")+(" — full cycle" if col==0 else " — transition"),loc="left",fontsize=9)
                if col==1:ax.set_xlim(test.rapid_removal_start-timedelta(hours=12),test.rapid_removal_start+timedelta(hours=20))
                time_axis(ax,hours=col==1,maxticks=4 if col==0 else 6)
        handles,labels=axes[0,0].get_legend_handles_labels()
        fig.legend(handles,labels,loc="lower center",ncol=2,frameon=False,fontsize=8,bbox_to_anchor=(.5,-.006))
        fig.tight_layout(rect=(0,.055,1,1),h_pad=1.5,w_pad=1.2)
        finish(fig,f"Figure_S{i+1}",destination)
    print(f"Generated 5 main figures and 2 supplementary figures with Matplotlib {matplotlib.__version__}")

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=ROOT/"outputs")
    parser.add_argument("--output",type=Path,default=ROOT/"figures")
    args=parser.parse_args()
    draw(args.data,args.output)

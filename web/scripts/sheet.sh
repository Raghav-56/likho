#!/bin/sh
# Joins screenshots into one contact sheet: sheet.sh OUT.png COLUMNS WIDTH file...
out=$1; cols=$2; w=$3; shift 3
args=""; graph=""; n=0
for f in "$@"; do args="$args -i $f"; graph="$graph[$n:v]scale=$w:-1,pad=iw+16:ih+16:8:8:gray[v$n];"; n=$((n+1)); done
rows=$(( (n + cols - 1) / cols )); i=0; labels=""; layout=""
while [ $i -lt $n ]; do labels="$labels[v$i]"; x=$((i % cols)); y=$((i / cols))
  xs=0; k=0; while [ $k -lt $x ]; do xs="$xs+w0"; k=$((k+1)); done
  ys=0; k=0; while [ $k -lt $y ]; do ys="$ys+h0"; k=$((k+1)); done
  layout="$layout${layout:+|}${xs}_${ys}"; i=$((i+1)); done
ffmpeg -v error -y $args -filter_complex "$graph${labels}xstack=inputs=$n:layout=$layout:fill=gray" -frames:v 1 "$out"

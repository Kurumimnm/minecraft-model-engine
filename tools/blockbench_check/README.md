# blockbench_check

書き出した `.bbmodel` を本物のBlockbench（Web版）で開き、描画に使われる全頂点とUVを `model.json` と比べます。

```
git clone https://github.com/JannisX11/blockbench && (cd blockbench && npm ci --ignore-scripts && npm run build-web)
npm install
node check.mjs <blockbenchのフォルダ> asset.bbmodel shot.png > seen.json     # CHROME=でブラウザを指定
python compare.py build/asset seen.json
```

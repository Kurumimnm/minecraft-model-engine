# blockbench_check

書き出した `.bbmodel` を本物のBlockbench（Web版）で開き、描画に使われる全頂点とUVを `model.json` と比べます。

```
git clone https://github.com/JannisX11/blockbench && (cd blockbench && npm ci --ignore-scripts && npm run build-web)
npm install
node check.mjs <blockbenchのフォルダ> asset.bbmodel shot.png > seen.json     # CHROME=でブラウザを指定
python compare.py build/asset seen.json
```

4つ目の引数を付けると、Blockbench自身の書き出しで保存し直します。5つ目に直方体の名前を書くと、その1つを動かして広げてから保存します。手直しの取り込みの確認に使います。

```
node check.mjs <blockbenchのフォルダ> asset.bbmodel shot.png saved.bbmodel collar_01 > seen.json
```

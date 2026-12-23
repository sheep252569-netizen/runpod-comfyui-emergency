# RunPod 緊急用 ComfyUI

モデルなしの最低限構成です。ComfyUI・公式Manager・JupyterLabのみを含めます。
Paperspaceや博士のテンプレートを使用せず、既存環境には触れません。

## 保存先

| 対象 | 場所 |
|---|---|
| ComfyUI・Manager・Python・PyTorch・JupyterLab | Dockerイメージ内 `/opt/ComfyUI` と `/opt/conda` |
| モデル・LoRA | Global Volume `/workspace-global/models/` |
| 入力画像・出力画像 | Global Volume `/workspace-global/input/`、`output/` |
| ワークフロー・画面設定・Managerのテキスト設定 | Global Volume `/workspace-global/state/comfy-user/` |
| SQLite・ロック・キャッシュ・一時ファイル | Pod内 `/opt/runtime/` |

Global Volumeは必ず `/workspace-global` に接続します。未接続なら起動を中止します。
ComfyUIはローカルディスクで通常のファイル操作を行い、UIでの設定・ワークフロー保存が成功した直後、応答前にGlobal Volumeへ書き出します。
通常のワークフロー保存はComfyUI画面から行ってください。Jupyterでローカル設定を直接編集した場合は、2秒間隔の補助同期完了を待ちます。
ブラウザで未保存の作業、実行キュー、履歴用SQLiteは引き継ぎません。
Managerでのノード導入・Python追加・本体更新はコンテナ破棄で消えるため、恒久追加はDockerイメージを再ビルドします。

## 初回の準備

1. このディレクトリの内容をGitHubリポジトリ直下へ配置します。
2. GitHub ActionsがDockerビルド、CPU起動テスト、コンテナ再作成テストを実行し、成功時のみGHCRへ公開します。
3. GHCRのイメージを匿名取得可能にします。公開する内容はアプリと起動コードのみで、モデル・画像・認証情報は含めません。
4. `runpod-template.json` のimageNameに、ビルド結果の `ghcr.io/...@sha256:...` を設定して自分専用テンプレートへ登録します。
5. Global Volumeを接続し、A5000 24GBを選択します。GPU起動は料金確認・ユーザー承認後に行います。

ビルド時にPythonライブラリは取得しますが、AIモデル・LoRAの取得処理はありません。
起動時はpip install、git pull、本体更新、モデルダウンロードを行いません。
100GB無料枠はアカウント全体の合計で、読み書きは別料金です。Global Volumeの容量は自動で増えるため、100GBは強制上限ではありません。
今回の空の環境はごく小容量です。今後モデルや出力を追加する際は、全Global Volumeの合計を100GB未満に管理します。

## 接続

PodのConnectからHTTP 8188でComfyUI、HTTP 8888でJupyterLabを開きます。
Pod起動ログの「アクセスキー」は両画面で使用でき、このPodに限り有効です。
アクセスキーをコードやDockerイメージへ保存しません。外部にはComfyUIの認証プロキシのみを公開し、本体は127.0.0.1:8189で動かします。
JupyterLabもトークン認証を有効にしています。
ComfyUIとJupyterLabは日本語を初期設定します。Managerなどの一部表示は提供元の英語表記です。
モデル未導入なので、今回の確認範囲は画面・Manager・設定保存・Jupyter起動までです。画像生成はまだ行えません。

## 使用終了とPod破棄

1. 生成を停止し、ワークフローを名前付きで保存します。
2. 必要な出力画像をダウンロードし、保存エラーがないことを確認します。
3. RunPodのPodをTerminateします。Global VolumeとGHCRイメージは削除しません。

## 次回の起動

1. 自分専用テンプレートを選び、RTX A5000 24GBを選択します。
2. 同じGlobal Volumeを `/workspace-global` に接続し、現在の料金を確認してDeployします。
3. Connect → HTTP 8188を開き、今回のPodのアクセスキーを入力します。設定とワークフローが自動復元されます。

テンプレート単体では既存Global Volumeの接続まで保証されないため、登録時に実際のRunPod画面で確認します。
もしテンプレートへVolumeを固定できない場合は、Storageの同じGlobal Volumeから「Configure Pod with volume」で専用テンプレートを選択する手順にします。

## 検証範囲

- ローカル: Python構文、永続化ロジック、構築設定の整合性。
- GitHub Actions: GPUなしでComfyUI・Manager・Jupyterと保存・コンテナ破棄後の復元を検証。
- RunPod: GPU料金を提示して承認を受けた後、実際のGlobal VolumeマウントとA5000上の画面起動を確認。
- モデル未取得のため、画像生成・モデル読み込みは今回の検証対象外。

## 参照

- https://docs.runpod.io/storage/globalvolume/overview
- https://docs.runpod.io/pods/templates/create-custom-template
- https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry
- https://github.com/Comfy-Org/ComfyUI

長期間未使用時や残高不足時のGlobal Volume削除規定にも注意してください。重要データの唯一の保管場所にはしません。

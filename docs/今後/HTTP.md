# 今後の候補: HTTP

HTTP のサーバーは [suru-lang/http](https://github.com/suru-lang/http) に移しました。サーバーの候補(キャッシュの見出し、大きいファイルを分けて送るなど)は、そのリポジトリの README の「今後の候補」に書きます。ここには本体の側で要るものを書きます。

- HTTP.suru を変えたら `tests/http/HTTP.suru` の写しも同じにする(写しを取ってくる仕組みにするか)
- 静的配信で Last-Modified・ETag を送る(本体の「ファイル」の `情報取得する` で大きさと更新時刻が取れるようになった。suru-lang/http で作る)

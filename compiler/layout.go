// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 sugarsweetrobotics

package compiler

// 字下げの木(以下・以上のまとまり)。Python 版の相手は suru_lang/layout.py(末尾の mergePiped などは suru_lang/parser.py)。

// --- レイアウト ---

type LNode struct {
	Line     *Line
	Children []*LNode
}

func buildLayout(lines []*Line) []*LNode {
	lines = expandExterns(lines)
	pos := 0
	var block func(minIndent int) []*LNode
	block = func(minIndent int) []*LNode {
		var nodes []*LNode
		if pos >= len(lines) {
			return nodes
		}
		indent := lines[pos].Indent
		for pos < len(lines) {
			ln := lines[pos]
			if ln.Indent < indent {
				if ln.Indent >= minIndent {
					raise(ln.Number, "インデントがそろっていません")
				}
				break
			}
			if ln.Indent > indent {
				raise(ln.Number, "予期しないインデントです")
			}
			pos++
			node := &LNode{Line: ln}
			if (!ln.Closed || opensIka(ln)) && pos < len(lines) && lines[pos].Indent > indent {
				node.Children = block(indent + 1)
			}
			// 行頭が ならば/そうでなければ の行は前の文の続き。
			// 「… ならば 以下の手順です」の後は、深い行の「以上」で閉じていれば続ける(#190)
			first := ln.Tokens[0]
			if len(nodes) > 0 && !ln.Closed && !nodes[len(nodes)-1].Line.Closed && first.Kind == TokKw && continuationKeywords[first.S] &&
				(!opensIka(nodes[len(nodes)-1].Line) || ikaClosedDeep(nodes[len(nodes)-1])) {
				prev := nodes[len(nodes)-1]
				prev.Children = append(prev.Children, node)
			} else {
				nodes = append(nodes, node)
			}
		}
		return nodes
	}
	top := block(0)
	if len(lines) > 0 && lines[0].Indent != 0 {
		raise(lines[0].Number, "最初の行はインデントできません")
	}
	return closeIjou(top)
}

// opensIka は「… とは 以下の手順です」で終わる行か
func opensIka(ln *Line) bool {
	ts := nosep(ln.Tokens)
	return len(ts) > 0 && ts[len(ts)-1].Kind == TokKw && (ikaWords[ts[len(ts)-1].S] || isTestHead(ts[len(ts)-1]) && len(ts) == 1)
}

// ikaClosedDeep は「以下の手順です」の行で、深い行の「以上」で既に閉じているか(その後の続きの行は式の続き)
func ikaClosedDeep(n *LNode) bool {
	for _, c := range n.Children {
		if isIjou(c.Line) {
			return true
		}
	}
	return false
}

// isIjou は「以上」だけの行(文)か
func isIjou(ln *Line) bool {
	ts := nosep(ln.Tokens)
	return len(ts) == 1 && isKw(ts[0], KwIjou)
}

// ijouThenMore は「以上」の後に同じ深さで文が続くなら、そう知らせる
// (場合分けを閉じる「以上」は場合と同じ深い行にあるので、ここには来ない)
func ijouThenMore(n *LNode) {
	for k := 0; k+1 < len(n.Children); k++ {
		if isIjou(n.Children[k].Line) {
			raise(n.Children[k+1].Line.Number, "「"+KwIjou+"」の後に文があります(手順の文は「"+KwIjou+"」の前に書きます)")
		}
	}
}

func ikaMissing(n *LNode) {
	ts := nosep(n.Line.Tokens)
	raise(n.Line.Number, "「"+ts[len(ts)-1].S+"です」を閉じる「"+KwIjou+"」がありません(手順の最後の文の後に「"+KwIjou+"」だけの行を書きます)")
}

// closeIjou は「以下の手順です」の行に、「以上」までの文を深い行としてまとめる(「以上」の行は取り除く)。
// 文は深い行か、同じ字下げで続く行(句読点の書き方では続く文)。「以上」は最後の深い行か、頭と同じ字下げの行
func closeIjou(nodes []*LNode) []*LNode {
	var out []*LNode
	for i := 0; i < len(nodes); {
		var n *LNode
		n, i = closeOne(nodes, i)
		out = append(out, n)
	}
	return out
}

func closeOne(nodes []*LNode, i int) (*LNode, int) {
	n := nodes[i]
	i++
	n.Children = closeIjou(n.Children)
	if !opensIka(n.Line) {
		return n, i
	}
	if j := ijouBeforeContinuation(n); j >= 0 && !isTestHead(nosep(n.Line.Tokens)[0]) {
		// 「もし … ならば 以下の手順です」+ 深い行 + 「以上」の後に「そうでなければ …」(#190):
		// 手順の文を DO の字句にして行に入れ、続きの行を深い行として残す
		body, rest := n.Children[:j], n.Children[j+1:]
		if len(body) == 0 {
			ts := nosep(n.Line.Tokens)
			raise(n.Line.Number, "「"+ts[len(ts)-1].S+"です」と「"+KwIjou+"」の間に文がありません")
		}
		toks := n.Line.Tokens
		k := -1
		for x, t := range toks {
			if t.Kind == TokKw && ikaWords[t.S] {
				k = x
			}
		}
		do := &Token{Kind: TokDo, S: toks[k].S, Form: toks[k].S, Line: toks[k].Line, Do: body}
		line := append(append(append([]*Token{}, toks[:k]...), do), toks[k+1:]...)
		n.Line = &Line{Indent: n.Line.Indent, Tokens: line, Number: n.Line.Number, Closed: n.Line.Closed}
		n.Children = rest
		return n, i
	}
	if len(n.Children) > 0 {
		if isIjou(n.Children[len(n.Children)-1].Line) {
			n.Children = n.Children[:len(n.Children)-1]
		} else if i < len(nodes) && isIjou(nodes[i].Line) {
			i++
		} else {
			ijouThenMore(n)
			ikaMissing(n)
		}
	} else {
		var body []*LNode
		for i < len(nodes) && !isIjou(nodes[i].Line) {
			var m *LNode
			m, i = closeOne(nodes, i)
			body = append(body, m)
		}
		if i >= len(nodes) {
			ikaMissing(n)
		}
		i++
		n.Children = body
	}
	if len(n.Children) == 0 {
		ts := nosep(n.Line.Tokens)
		raise(n.Line.Number, "「"+ts[len(ts)-1].S+"です」と「"+KwIjou+"」の間に文がありません")
	}
	return n, i
}

// ijouBeforeContinuation は、深い行の「以上」の後に続きの行(ならば・そうでなければ)だけがあれば、その「以上」の位置を返す(なければ -1)
func ijouBeforeContinuation(n *LNode) int {
	j := -1
	for k, c := range n.Children {
		if isIjou(c.Line) {
			j = k
			break
		}
	}
	if j < 0 || j == len(n.Children)-1 {
		return -1
	}
	for _, c := range n.Children[j+1:] {
		ts := nosep(c.Line.Tokens)
		if len(ts) == 0 || ts[0].Kind != TokKw || !continuationKeywords[ts[0].S] {
			return -1
		}
	}
	return j
}

func flatten(node *LNode) []*Token {
	return withChildren(node.Line.Tokens, node.Children)
}

func isKw(t *Token, v string) bool { return t != nil && t.Kind == TokKw && t.S == v }
func isPart(t *Token, v string) bool {
	return t != nil && t.Kind == TokPart && (v == "" || t.S == v)
}

func mergePiped(args Args, piped Node, key string) Args {
	out := make(Args, 0, len(args)+1)
	if given, ok := args.Get(key); ok {
		var items []Node
		if l, ok := given.(*ListLit); ok {
			items = l.Items
		} else {
			items = []Node{given}
		}
		for _, a := range args {
			if a.Part == key {
				out = append(out, Arg{key, &ListLit{Items: append([]Node{piped}, items...)}})
			} else {
				out = append(out, a)
			}
		}
		return out
	}
	out = append(out, Arg{key, piped})
	return append(out, args...)
}

"""Real RTX 5060 GPU Benchmark for TunVN v4.10.0 Turbo Qwen3 Translation Engine."""
import threading
import qwen_local as Q

SAMPLE_ZH = [
    '你到底想干什么？', '别过来，我警告你！', '这件事情没你想的那么简单。', '五千块钱，你开什么玩笑？',
    '我等了你整整三年。', '既然如此，我们没什么好谈的。', '快走，他们马上就要追上来了！', '冷静点，听我把话说完。',
    '这个秘密绝对不能让任何人知道。', '你真的以为我会相信你的鬼话吗？', '老板，这批货已经全部检查完毕。', '很好，立刻安排人送去码头。',
    '等等，好像有人在跟踪我们。', '别回头，继续往前走。', '小姐，前面路口右转就到了。', '谢谢师傅，不用找了。',
    '你怎么会出现在这里？', '我只是碰巧路过而已。', '少装蒜了，把东西交出来！', '有本事你自己来拿啊。',
    '今天的天气真不错，我们去散步吧。', '好啊，顺便去买杯奶茶。', '你最近是不是太累了？', '还好，就是项目快截止了。',
    '千万别勉强自己，身体要紧。', '我知道了，谢谢你一直陪着我。', '喂，请问是林先生吗？', '是我，请问您哪位？',
    '您的快递已经放到前台了。', '好的，我马上下去拿。', '这顿饭我请，谁也别跟我抢。', '那我们可就不客气了！',
    '时间不早了，我先送你回去。', '不用麻烦了，我自己打车就行。', '大晚上的不安全，上车吧。', '那好吧，麻烦你了。',
    '明天早上九点准时开会。', '明白，我已经把资料准备好了。', '一切就拜托你了！',
]


def run_case(label, cues, model, mode, use_cache=False):
    r = Q.translate_turbo(cues, model, speed_mode=mode, use_cache=use_cache, cancel=threading.Event())
    p = r['profile']
    ok = len(r['translated'])
    s1 = r['translated'].get(1, '')
    s4 = r['translated'].get(4, '')
    print(
        f"{label:14s} | {model:8s} | {ok:3d}/{len(cues):3d} | total={p['total_s']:5.2f}s "
        f"(load={p['load_s']:.2f}s, eval={p['eval_s']:.2f}s) | {p['tokens_per_second']:5.1f} tok/s | "
        f"{p['cues_per_second']:5.2f} cues/s | reqs={p['requests']} retries={p['retries']} | "
        f"dev={p['device']} VRAM={p['vram_gb']}GB | cache={p['cache_hits']} | #1={s1!r} | #4={s4!r}"
    )


if __name__ == '__main__':
    cues39 = [{'id': f'c{i}', 'text': t, 'a': i * 2000, 'b': i * 2000 + 1800} for i, t in enumerate(SAMPLE_ZH)]
    cues100 = [{'id': f'h{i}', 'text': SAMPLE_ZH[i % 39], 'a': i * 2000, 'b': i * 2000 + 1800} for i in range(100)]

    Q.clear_qwen_cache()
    run_case('8B_BAL_39', cues39, 'qwen3:8b', 'Cân bằng', use_cache=True)
    run_case('8B_CACHE_39', cues39, 'qwen3:8b', 'Cân bằng', use_cache=True)
    run_case('4B_FAST_39', cues39, 'qwen3:4b', 'Siêu nhanh', use_cache=False)
    run_case('4B_FAST_100', cues100, 'qwen3:4b', 'Siêu nhanh', use_cache=False)

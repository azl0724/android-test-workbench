"""Repeated completed user-action sequences, not proof of a page cycle."""


def comparable_signature(event):
    target = event.get('target')
    digest = event.get('value_digest', '')
    if not isinstance(target, str) or not target.strip():
        return None
    # Value-less navigation is meaningful; an input with no value evidence is not.
    if event['operation'] == 'input' and (not isinstance(digest, str) or not digest.strip()):
        return None
    return event['operation'], target, digest


def repeated_sequences(events):
    segments, current, position = [], [], 0
    for event in events:
        if event['category'] == 'user_action':
            position += 1
        # Recovery/retry may change state. Unknown observations also break the
        # evidence chain; never glue completed actions across these boundaries.
        if (event['status'] != 'completed' or event['category'] in {'recovery', 'retry'} or
                (event['category'] == 'user_action' and comparable_signature(event) is None)):
            if current:
                segments.append(current)
                current = []
        elif event['category'] == 'user_action':
            current.append((position, event))
    if current:
        segments.append(current)
    result = []
    for segment in segments:
        signatures = [comparable_signature(e) for _, e in segment]
        start = 0
        while start < len(segment):
            # Z-prefix lengths for this suffix: linear work per starting point,
            # bounded quadratic overall for the trace's existing 1000-event cap.
            suffix = signatures[start:]
            z = [0] * len(suffix)
            left = right = 0
            for i in range(1, len(suffix)):
                if i <= right:
                    z[i] = min(right - i + 1, z[i - left])
                while i + z[i] < len(suffix) and suffix[z[i]] == suffix[i + z[i]]:
                    z[i] += 1
                if i + z[i] - 1 > right:
                    left, right = i, i + z[i] - 1
            period = next((p for p in range(1, len(suffix)//2 + 1) if z[p] >= p), None)
            if period is None:
                start += 1
                continue
            repetitions = 1 + z[period] // period
            stop = start + period * repetitions
            result.append(dict(period=period, repetitions=repetitions,
                user_event_positions=[p for p, _ in segment[start:stop]],
                dispatch_ids=[e['id'] for _, e in segment[start:stop]],
                unit=[dict(operation=operation, target=target, value_digest=digest)
                      for operation, target, digest in signatures[start:start+period]]))
            start = stop
    return result

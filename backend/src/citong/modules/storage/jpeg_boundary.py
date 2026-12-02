"""Bounded JPEG marker/entropy framing, followed by a real pixel decoder.

ITU-T T.81 Annex B framing: segment lengths delimit APP/COM data, FF00 escapes
entropy bytes, RST markers stay within a scan, and a marker ends the scan. This
does not validate entropy coefficients; Pillow must still fully decode pixels.
"""


class JpegBoundaryError(ValueError):
    pass


def inspect_jpeg_boundary(stream, size, metadata_budget):
    if type(size) is not int or not 0 < size <= 20 * 1024 * 1024:
        raise JpegBoundaryError("IMAGE_DECODE_INVALID")
    stream.seek(0)
    data = stream.read(size + 1)
    if len(data) != size or data[:2] != b"\xff\xd8":
        raise JpegBoundaryError("IMAGE_MEDIA_TYPE_MISMATCH")
    position, scans, metadata, restarts, stuffed, fill = 2, 0, 0, 0, 0, 0
    entropy = False
    while position < size:
        if entropy:
            marker_start = data.find(b"\xff", position)
            if marker_start < 0:
                break
        else:
            marker_start = position
            if data[marker_start] != 0xFF:
                raise JpegBoundaryError("IMAGE_DECODE_INVALID")
        position = marker_start + 1
        extra_fill = 0
        while position < size and data[position] == 0xFF:
            position += 1
            extra_fill += 1
        if position == size:
            break
        marker = data[position]
        position += 1
        fill += extra_fill
        if entropy and marker == 0x00:
            # Stuffing is exactly FF00; fill bytes precede markers, not data.
            if extra_fill:
                raise JpegBoundaryError("IMAGE_DECODE_INVALID")
            stuffed += 1
            continue
        if entropy and 0xD0 <= marker <= 0xD7:
            restarts += 1
            continue
        if marker == 0x01:  # standalone TEM, never a length-prefixed segment
            continue
        entropy = False
        if marker == 0xD9:
            if not scans or position != size:
                raise JpegBoundaryError("IMAGE_DECODE_INVALID")
            return {
                "scans": scans,
                "metadata_bytes": metadata,
                "restart_markers": restarts,
                "stuffed_bytes": stuffed,
                "marker_fill_bytes": fill,
                "eoi_end": position,
            }
        if marker < 0xC0 or marker == 0xD8 or 0xD0 <= marker <= 0xD7:
            raise JpegBoundaryError("IMAGE_DECODE_INVALID")
        if size - position < 2:
            raise JpegBoundaryError("IMAGE_DECODE_INVALID")
        length = int.from_bytes(data[position : position + 2], "big")
        if length < 2 or length > size - position:
            raise JpegBoundaryError("IMAGE_DECODE_INVALID")
        if marker == 0xFE or 0xE0 <= marker <= 0xEF:
            metadata += length - 2
            if metadata > metadata_budget:
                raise JpegBoundaryError("IMAGE_METADATA_BUDGET_EXCEEDED")
        if marker == 0xDA:
            # Ns, 2*Ns component selectors, and the three scan parameters.
            if length < 6 or not 1 <= data[position + 2] <= 4:
                raise JpegBoundaryError("IMAGE_DECODE_INVALID")
            if length != 6 + 2 * data[position + 2]:
                raise JpegBoundaryError("IMAGE_DECODE_INVALID")
            scans += 1
            entropy = True
        position += length
    raise JpegBoundaryError("IMAGE_DECODE_INVALID")

import argparse
import av
import os
import sys
import typing
from pathlib import Path
from mcap_protobuf.writer import Writer
from foxglove.CompressedVideo_pb2 import CompressedVideo

def verify_no_b_frames(filepath: typing.Union[str, Path]):
    """
    Decodes the video to reliably check for B-frames.
    Raises ValueError if a B-frame is found.
    """
    bidirectional = 3
    try:
        with av.open(filepath) as container:
            stream = container.streams.video[0]
            for frame in container.decode(stream):
                if frame.pict_type == bidirectional:
                    raise ValueError(f"B-frame detected. Please re-encode without B-frames.")

    except Exception as e:
        raise


def packet_reader(filepath: typing.Union[str, Path], rate: float, verbose=False):
    """
    Yields (sec, nsec, data_blob) for each video frame from a raw AV1 stream.
    Manually prepends the Sequence Header OBU to keyframes.
    """

    # In a real-world scenario, this would be the current system time
    stat_result = os.stat(filepath)
    video_start_time_sec = stat_result.st_mtime

    with av.open(filepath, format="ivf") as container:
        video_stream = container.streams.video[0]

        # Calculate the duration of one frame in seconds (as a float)
        frame_duration_sec = 1.0 / float(rate)

        # Get the Sequence Header
        if not video_stream.codec_context.extradata:
             raise ValueError("Could not extract AV1 Sequence Header (extradata). Aborting.")
        
        sequence_header_data = bytes(video_stream.codec_context.extradata)

        if verbose:
            print(f"Generator is ready. AV1 Sequence Header is {len(sequence_header_data)} bytes.")

        frame_count = 0

        for packet in container.demux(video_stream):

            # Convert the packet to raw bytes
            data_blob = bytes(packet)

            if packet.is_keyframe:
                if verbose:
                    print(f"  -> Frame {frame_count}: Keyframe. Prepending Sequence Header.")
                data_blob = sequence_header_data + data_blob
            elif verbose:
                print(f"  -> Frame {frame_count}: Inter-frame.")

            frame_offset_sec = frame_count * frame_duration_sec
            frame_unix_time_sec = video_start_time_sec + frame_offset_sec
            sec = int(frame_unix_time_sec)
            nsec = int((frame_unix_time_sec % 1) * 1_000_000_000)

            frame_count += 1

            yield (sec, nsec, data_blob)

        if verbose:
            print(f"Generator finished. Total frames yielded: {frame_count}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("infile")
    parser.add_argument("rate", type=float)
    parser.add_argument("output")
    parser.add_argument("--skipverify", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if not os.path.isfile(args.infile):
        print(f"Could not find file: {args.infile}. Please try again.")
        sys.exit(1)

    if args.skipverify:
        if args.verbose:
            print("Skipping verify step: B-frames may be included in result!")
    else:
        try:
            verify_no_b_frames(args.infile)
        except ValueError as e:
            print(f"Error: {e}")
            sys.exit(1)

    try:
        with open(args.output, "wb") as f, Writer(f) as writer:

            # Loop through the generator
            for sec, nsec, data_blob in packet_reader(args.infile, args.rate, verbose=args.verbose):

                # Create message objects.
                video_msg = CompressedVideo()

                video_msg.timestamp.seconds = sec
                video_msg.timestamp.nanos = nsec
                video_msg.frame_id = "front_camera"
                video_msg.format = "av1"
                video_msg.data = data_blob

                # Calculate log time
                log_time_ns = (sec * 1_000_000_000) + nsec

                # Write the message object
                writer.write_message(
                    topic="/video/compressed",
                    message=video_msg,
                    log_time=log_time_ns,
                    publish_time=log_time_ns
                )

    except (av.error.OptionNotFoundError, av.error.ValueError) as e:
        print("Error: Perhaps the 'h264_mp4toannexb' filter is not set up.")
        print("Make sure your PyAV/FFmpeg build includes this filter.")
        print(e)
        sys.exit(1)

    if args.verbose:
        print(f"MCAP file written to {args.output}")


if __name__ == "__main__":
    main()

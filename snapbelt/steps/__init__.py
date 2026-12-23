"""Every step type, by its name in a chain file. It never imports Qt."""

from . import colour, decorate, details, effects, flow, output, pieces, selection, size, surround, together

STEPS = {
    step.kind: step
    for step in (
        size.Resize,
        size.Crop,
        size.AutoCrop,
        size.Rotate,
        size.Flip,
        size.Straighten,
        size.Shift,
        size.SetDpi,
        *colour.COLOUR_STEPS,
        *effects.EFFECT_STEPS,
        decorate.TextMark,
        decorate.ImageMark,
        *surround.SURROUND_STEPS,
        *selection.SELECTION_STEPS,
        details.SetMetadata,
        details.RemoveMetadata,
        details.ShiftDate,
        details.FileDate,
        flow.Filter,
        output.Save,
        output.SaveForWeb,
        pieces.SaveVector,
        output.CopyOriginal,
        output.MoveOriginal,
        output.DeleteOriginal,
        *pieces.PIECE_STEPS,
        *together.TOGETHER_STEPS,
    )
}

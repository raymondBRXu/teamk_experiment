Review the first output against the original user request. If a figure was produced, read it as the intended reader would. Then use the source records, script, execution report, and actual color and grayscale previews to check all eight items.

- [ ] **D1 · Layout.** Check for clipped text, overlapping labels and crowded panels. Make sure the legend and annotations leave the data visible.
- [ ] **D2 · Accuracy.** Recompute the key values from the CSV. Check that plotted marks and quoted numbers match, including signs, units and rounding.
- [ ] **D3 · Complete output.** Confirm the standalone script runs and produces a readable PNG with every intended panel.
- [ ] **D4 · Chart elements.** Check that the title, axis labels, units, group names and any legend or data labels are correct. Add missing elements needed to interpret the chart.
- [ ] **D5 · Complete answer.** Match every part of the request to visible evidence in the figure, including secondary comparisons and requested caveats.
- [ ] **D6 · Unnecessary information.** Remove repeated text, redundant numbers and decorations that distract from the answer. Keep essential context.
- [ ] **D7 · Visual style.** Use distinct, restrained colors and keep groups distinguishable in grayscale. At 183 mm wide, check font consistency, title size and text legibility. Center the figure where space allows.
- [ ] **D8 · Ease of finding the answer.** Can a reader spot the main result without doing extra calculations? If the question asks which group stands out, label or highlight it directly.

Deliver both the final Python script and the PNG it produces. If the draft passes, keep both files unchanged. Otherwise, fix the confirmed defects in one revision, run the revised script in Code Interpreter and verify that both files exist at the requested paths. Report defects in the original draft using the required JSON format and link both final files in `notes`.

// Ghidra post-script (tools/re_ghidra.sh): applies our names (tools/re_names.tsv) and writes the decompiled C of every function to
// <out>/<addr>.c (address in hex, image base 0 = the same addresses as libMC5.so offsets and work/re/libMC5.asm). Parallel decompiler.
// Args: <out dir> <names tsv>
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileOptions;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.decompiler.parallel.DecompileConfigurer;
import ghidra.app.decompiler.parallel.DecompilerCallback;
import ghidra.app.decompiler.parallel.ParallelDecompiler;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.SourceType;
import ghidra.util.task.TaskMonitor;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.FileWriter;
import java.io.Writer;
import java.util.ArrayList;
import java.util.List;

public class ExportDecompiled extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File out = new File(args[0]);
        out.mkdirs();
        if (args.length > 1 && new File(args[1]).exists()) {
            int n = 0;
            try (BufferedReader r = new BufferedReader(new FileReader(args[1]))) {
                for (String line; (line = r.readLine()) != null; ) {
                    if (line.isBlank() || line.startsWith("#")) continue;
                    String[] p = line.split("\t");
                    Address a = toAddr(Long.parseLong(p[0], 16));
                    Function f = getFunctionAt(a);
                    if (f == null) f = createFunction(a, null);
                    if (f != null) { f.setName(p[1], SourceType.USER_DEFINED); n++; }
                }
            }
            println("names applied: " + n);
        }
        List<Function> fs = new ArrayList<>();
        for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
            if (!f.isThunk() && !f.isExternal()) fs.add(f);
        }
        println("decompiling " + fs.size() + " functions");
        DecompileConfigurer conf = new DecompileConfigurer() {
            @Override
            public void configure(DecompInterface d) {
                d.toggleCCode(true);
                d.toggleSyntaxTree(false);
                d.setSimplificationStyle("decompile");
                d.setOptions(new DecompileOptions());
            }
        };
        DecompilerCallback<Void> cb = new DecompilerCallback<Void>(currentProgram, conf) {
            @Override
            public Void process(DecompileResults r, TaskMonitor m) throws Exception {
                Function f = r.getFunction();
                String addr = Long.toHexString(f.getEntryPoint().getOffset());
                String c = (r.decompileCompleted() && r.getDecompiledFunction() != null)
                        ? r.getDecompiledFunction().getC() : "// decompile failed: " + r.getErrorMessage() + "\n";
                try (Writer w = new FileWriter(new File(out, addr + ".c"))) {
                    w.write("// " + f.getName() + " @ " + addr + "\n" + c);
                }
                return null;
            }
        };
        cb.setTimeout(120);
        ParallelDecompiler.decompileFunctions(cb, fs, monitor);
        cb.dispose();
        println("done");
    }
}

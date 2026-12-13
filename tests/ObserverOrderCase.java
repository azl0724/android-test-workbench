package workbench.runner;

import java.util.HashMap;
import java.util.Map;

public final class ObserverOrderCase {
    public static void main(String[] args) {
        Map<String,Object> marks = new HashMap<>();
        String challenge = new String(new char[64]).replace((char)0, 'a');
        marks.put("challenge", challenge);
        marks.put("opened", 2L);
        marks.put("started", 4L);
        marks.put("deleted", 6L);
        marks.put("dead", 7L);
        if (!ObserverCorrelation.ordered(marks,challenge,"s","s","s",1,3,5)
                || ObserverCorrelation.ordered(marks,challenge,"s","s","other",1,3,5)
                || ObserverCorrelation.ordered(marks,challenge,"s","s","s",1,3,4)
                || ObserverCorrelation.ordered(marks,challenge,"s","s","s",2,3,5))
            throw new AssertionError();
        marks.remove("dead");
        if (ObserverCorrelation.ordered(marks,challenge,"s","s","s",1,3,5))
            throw new AssertionError();
    }
}
